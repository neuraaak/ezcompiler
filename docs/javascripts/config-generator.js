// Turn the static configuration tabs into a form that writes the file.
//
// Use cases, options, defaults and conditions come from the JSON embedded in
// the page, generated from the library by .scripts/dev/generate_docs_widgets.py.

// ---- Rendering: same rules as generate_docs_widgets.py ----

const SECTIONS = [
  "", "include_files", "compilation", "compiler", "installer", "release", "upload",
];

function applies(item, values) {
  return Object.entries(item.when ?? {}).every(([name, allowed]) =>
    allowed.includes(values[name]),
  );
}

function resolveValues({ groups }, answers, format) {
  const fields = groups.flatMap((group) => group.fields);
  const values = {};
  for (const { name, value } of fields) {
    const answer = answers[name];
    values[name] = answer === undefined || answer === "" ? value : answer;
  }
  values.format = format;
  const resolved = { ...values };
  for (const field of fields) {
    if (!applies(field, values)) resolved[field.name] = field.default;
  }
  return resolved;
}

function buildSections({ groups }, values) {
  const sections = Object.fromEntries(SECTIONS.map((name) => [name, []]));
  for (const field of groups.flatMap((group) => group.fields)) {
    const value = values[field.name];
    const isDefault = JSON.stringify(value) === JSON.stringify(field.default);
    if ((field.always || !isDefault) && applies(field, values)) {
      sections[field.section].push([field.key, value]);
    }
  }
  return sections;
}

function literal(value, python = false) {
  if (typeof value === "boolean") {
    const text = String(value);
    return python ? text[0].toUpperCase() + text.slice(1) : text;
  }
  if (Array.isArray(value)) return `[${value.map((item) => literal(item)).join(", ")}]`;
  // YAML, TOML and Python all read JSON strings, except for these characters.
  return JSON.stringify(value).replace(
    /[\x7f-\x9f\u2028\u2029\ufeff]/g,
    (char) => String.raw`\u${char.codePointAt(0).toString(16).padStart(4, "0")}`,
  );
}

function renderSections(sections, compiler, { header, table, pair }) {
  const lines = [...header, ...sections[""].map(([key, value]) => pair("", key, value))];
  for (const section of SECTIONS.slice(1)) {
    if (!sections[section].length) continue;
    lines.push(
      "",
      table(section === "compiler" ? compiler : section),
      ...sections[section].map(([key, value]) => pair("  ", key, value)),
    );
  }
  return lines;
}

const YAML_STYLE = {
  header: [],
  table: (name) => `${name}:`,
  pair: (indent, key, value) => `${indent}${key}: ${literal(value)}`,
};

const TOML_STYLE = {
  header: ["[tool.ezcompiler]"],
  table: (name) => `[tool.ezcompiler.${name}]`,
  pair: (_, key, value) => `${key} = ${literal(value)}`,
};

function renderPython(sections) {
  const pairs = (entries) =>
    entries.map(([key, value]) => `    ${key}=${literal(value, true)},`);
  const mapping = (entries) => {
    const items = entries.map(([key, value]) => `"${key}": ${literal(value, true)}`);
    return `{${items.join(", ")}}`;
  };
  // The compiler section holds free options, except this CompilerConfig field.
  const optimize = sections.compiler.filter(([key]) => key === "optimize");
  const options = sections.compiler.filter(([key]) => key !== "optimize");
  const { installer } = sections;

  return [
    "from ezplog import Ezpl",
    "",
    "from ezcompiler import CompilerConfig, EzCompiler",
    ...(installer.length ? ["from ezcompiler.shared import InstallerConfig"] : []),
    "",
    "Ezpl()  # Shows the progress of the build.",
    "",
    "config = CompilerConfig(",
    ...pairs(sections[""]),
    `    include_files=${mapping(sections.include_files)},`,
    ...pairs(sections.compilation),
    ...pairs(optimize),
    ...(options.length ? [`    compiler_options=${mapping(options)},`] : []),
    ...(installer.length
      ? [
          "    installer=InstallerConfig(",
          ...pairs(installer).map((line) => `    ${line}`),
          "    ),",
        ]
      : []),
    ...pairs(sections.release),
    ...pairs(sections.upload),
    ")",
    "EzCompiler(config).run_pipeline(console=config.console)",
  ];
}

function renderConfig(model, answers, format) {
  const values = resolveValues(model, answers, format);
  const sections = buildSections(model, values);
  const compiler = model.compilers[values.compiler];
  const renderers = {
    yaml: () => renderSections(sections, compiler, YAML_STYLE),
    toml: () => renderSections(sections, compiler, TOML_STYLE),
    python: () => renderPython(sections),
  };
  return `${renderers[format]().join("\n")}\n`;
}

function renderCommands(model, answers, format) {
  const values = resolveValues(model, answers, format);
  const texts = (items) =>
    items.filter((item) => applies(item, values)).map(({ text }) => text);
  const extras = texts(model.extras).join(",");
  const lines = [`pip install "ezcompiler[${extras}]"`, ...texts(model.commands)];
  return `${lines.join("\n")}\n`;
}

// ---- Code blocks ----

const CODE_WORDS = {
  from: "kn", import: "kn", True: "kc", False: "kc", true: "kc", false: "kc",
};

function codeTokenClass(token, next) {
  if (token.startsWith("#")) return "c1";
  if (token.startsWith('"')) return "s2";
  if (/^\d/.test(token)) return "mi";
  return CODE_WORDS[token] ?? (next === "(" ? "nf" : "nt");
}

// Write into <code>, coloured with the Pygments classes the theme already
// styles. Tokens present before and after the change keep their element.
function writeCode(code, source) {
  const isShell = code.closest(".language-bash") !== null;
  const kept = Map.groupBy(code.querySelectorAll("[data-token]"), (el) => el.textContent);
  const parts = [];
  let end = 0;
  for (const { 0: token, index } of source.matchAll(/"(?:[^"\\]|\\.)*"|#.*|\w+/g)) {
    const gap = source.slice(end, index);
    end = index + token.length;
    const span = kept.get(token)?.shift() ?? document.createElement("span");
    const tokenClass = codeTokenClass(token, source[end]);
    span.className = isShell && tokenClass === "nt" ? "n" : tokenClass;
    span.dataset.token = "";
    span.textContent = token;
    parts.push(gap, span);
  }
  // The theme lays out the children of <code> as one grid row each.
  const block = document.createElement("span");
  block.append(...parts, source.slice(end));
  code.replaceChildren(block);
}

// Same, with the tokens gliding to their new place and the new ones fading in.
function morphCode(code, source) {
  const before = new Map();
  for (const token of code.querySelectorAll("[data-token]")) {
    before.set(token, token.getBoundingClientRect());
  }
  writeCode(code, source);
  if (!before.size || matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  for (const token of code.querySelectorAll("[data-token]")) {
    const from = before.get(token);
    const to = token.getBoundingClientRect();
    const start = from
      ? { transform: `translate(${from.x - to.x}px, ${from.y - to.y}px)` }
      : { opacity: 0 };
    token.animate([start, {}], { duration: 380, easing: "cubic-bezier(.2,.8,.2,1)" });
  }
}

// ---- Form ----

function createElement(tag, properties, ...children) {
  const element = Object.assign(document.createElement(tag), properties);
  element.append(...children);
  return element;
}

function createChoices({ name, label, value, choices }) {
  const options = choices.map((choice) => {
    const text = createElement("span", {}, choice.label);
    if (choice.detail) text.append(createElement("small", {}, choice.detail));
    const radio = createElement("input", {
      type: "radio", name, value: choice.value, checked: choice.value === value,
    });
    return createElement("label", {}, radio, text);
  });
  return createElement(
    "fieldset",
    {},
    createElement("legend", {}, label),
    createElement("div", { className: "ezc-choices" }, ...options),
  );
}

function createField(field) {
  if (field.choices) return createChoices(field);
  const text = createElement("span", {}, field.label);
  if (typeof field.value === "boolean") {
    const input = createElement("input", { type: "checkbox", name: field.name });
    return createElement("label", { className: "ezc-switch" }, text, input);
  }
  const input = createElement("input", {
    type: "text",
    name: field.name,
    placeholder: field.hint ?? String(field.value),
    spellcheck: false,
    autocomplete: "off",
  });
  if (typeof field.value === "number") input.inputMode = "numeric";
  return createElement("label", { className: "ezc-text" }, text, input);
}

// Read a control. An empty or invalid answer gives "": the value of the field.
function readAnswer(field, control) {
  if (typeof field.value === "boolean") return control.checked;
  const text = control.value.trim();
  if (Array.isArray(field.value)) {
    return text.split(",").map((item) => item.trim()).filter(Boolean);
  }
  if (typeof field.value === "number") return /^\d{1,9}$/.test(text) ? Number(text) : "";
  return text;
}

function mountConfigGenerator(generator) {
  // document$ may emit again for a page that is already set up.
  if (generator.querySelector("form")) return;

  const model = JSON.parse(generator.querySelector("script").textContent);
  const fields = model.groups.flatMap((group) => group.fields);
  const result = generator.querySelector(".ezc-generator__result");
  const [config, commands] = result.querySelectorAll("pre > code");
  const filename = result.querySelector(".filename");

  const useCases = createChoices({
    name: "use-case",
    label: "Use case",
    value: model.useCases[0].id,
    choices: model.useCases.map(({ id, label, detail }) => ({ value: id, label, detail })),
  });
  useCases.className = "ezc-generator__cases";
  const formats = createChoices({
    name: "format", label: "Format", value: "yaml", choices: model.formats,
  });
  formats.className = "ezc-generator__formats";

  const rows = new Map(fields.map((field) => [field, createField(field)]));
  // Same name: the browser keeps a single group open, the compilation first.
  const groups = model.groups.map((group, index) =>
    createElement(
      "details",
      { name: "ezc-options", open: index === 1 },
      createElement("summary", {}, group.label),
      createElement(
        "div",
        { className: "ezc-generator__options" },
        ...group.fields.map((field) => rows.get(field)),
      ),
    ),
  );
  const form = createElement(
    "form",
    {},
    useCases,
    createElement("div", { className: "ezc-generator__groups" }, ...groups),
    formats,
  );
  const notes = createElement("p", { className: "ezc-generator__notes" });
  notes.setAttribute("role", "status");
  result.append(notes);

  function update(write) {
    const format = form.elements.format.value;
    const answers = Object.fromEntries(
      fields.map((field) => [field.name, readAnswer(field, form.elements[field.name])]),
    );
    const values = resolveValues(model, answers, format);
    for (const [field, row] of rows) row.hidden = !applies(field, values);

    filename.textContent = model.formats.find(({ value }) => value === format).filename;
    write(config, renderConfig(model, answers, format));
    write(commands, renderCommands(model, answers, format));
    const text = model.notes
      .filter((note) => applies(note, values))
      .map((note) => note.text)
      .join(" ");
    // Announced by screen readers, so only touched when it changes.
    if (notes.textContent !== text) notes.textContent = text;
    notes.hidden = !text;
  }

  // Set the switches and choices of a use case. What the reader typed stays;
  // what the previous use case filled in goes.
  let filled = {};
  function selectUseCase() {
    const id = form.elements["use-case"].value;
    const { values } = model.useCases.find((useCase) => useCase.id === id);
    const texts = {};
    for (const field of fields) {
      const control = form.elements[field.name];
      const value = values[field.name] ?? field.value;
      if (typeof value === "boolean") control.checked = value;
      else if (field.choices) control.value = value;
      else {
        if (control.value === filled[field.name]) control.value = "";
        if (field.name in values && !control.value) {
          texts[field.name] = [value].flat().join(", ");
          control.value = texts[field.name];
        }
      }
    }
    filled = texts;
  }

  form.addEventListener("input", ({ target }) => {
    if (target.name === "use-case") selectUseCase();
    update(target.type === "text" ? writeCode : morphCode);
  });
  form.addEventListener("submit", (event) => event.preventDefault());

  generator.querySelector(".ezc-generator__static").hidden = true;
  generator.prepend(form);
  result.hidden = false;
  selectUseCase();
  update(writeCode);
}

document$.subscribe(() => {
  document.querySelectorAll(".ezc-generator").forEach(mountConfigGenerator);
});
