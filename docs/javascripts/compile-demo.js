// Replay the recorded terminal session: each command types itself, then the
// output it really displayed appears, and the files it produced.
//
// The page already contains the whole session and every file. What is on
// screen is a function of the elapsed time only, which is what lets the reader
// scrub. Visitors who prefer reduced motion keep the static version.

function commandState({ start, typed, end }, elapsed) {
  if (elapsed < start) return "pending";
  if (elapsed < typed) return "typing";
  return elapsed < end ? "running" : "done";
}

// Lines on screen at a given time; each frame replaces the end of the last one.
function outputLines(frames, elapsed) {
  let lines = [];
  for (const frame of frames) {
    if (frame.at > elapsed) break;
    lines = [...lines.slice(0, frame.from), ...frame.lines];
  }
  return lines;
}

function createDemoControls(duration) {
  const controls = document.createElement("div");
  controls.className = "ezc-demo__controls";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "md-button";
  const progress = document.createElement("input");
  progress.type = "range";
  progress.max = duration;
  progress.step = 100;
  progress.setAttribute("aria-label", "Demo progress");
  controls.append(button, progress);
  return { controls, button, progress };
}

function mountCompileDemo(demo, signal) {
  const timeline = JSON.parse(demo.querySelector("script").textContent);
  const duration = timeline.at(-1).end;
  const commands = [...demo.querySelectorAll(".ezc-demo__command")];
  const outputs = [...demo.querySelectorAll(".ezc-demo__output")];
  const files = [...demo.querySelectorAll("[data-command]")];
  const names = commands.map((command) => command.querySelector("kbd").textContent);
  const complete = outputs.map((output) => output.innerHTML);
  const terminal = demo.querySelector("pre");

  const { controls, button, progress } = createDemoControls(duration);
  terminal.closest("figure").after(controls);

  let elapsed = duration;
  let previous = null;
  let frame = 0;

  function render() {
    let current = 0;
    timeline.forEach((step, index) => {
      const state = commandState(step, elapsed);
      if (state !== "pending") current = index;
      const command = commands[index];
      command.dataset.state = state;
      const share = (elapsed - step.start) / (step.typed - step.start);
      const typed = Math.floor(Math.min(Math.max(share, 0), 1) * names[index].length);
      command.style.setProperty("--typed", typed);

      const html = outputLines(step.frames, elapsed)
        .map((line) => `<span>${line}\n</span>`)
        .join("");
      if (outputs[index].innerHTML !== html) outputs[index].innerHTML = html;
    });
    for (const file of files) {
      const { done, end } = timeline[file.dataset.command];
      file.classList.toggle("ezc-window--pending", elapsed < done);
      file.classList.toggle("ezc-window--new", elapsed >= done && elapsed < end);
    }
    progress.value = elapsed;
    progress.setAttribute(
      "aria-valuetext",
      `Step ${current + 1} of ${names.length}: ${names[current]}`,
    );
    const label = elapsed >= duration ? "Replay" : "Play";
    button.textContent = frame ? "Pause" : label;
  }

  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    render();
  }

  function tick(now) {
    // Bounded, so that a tab left in the background resumes where it was.
    elapsed = Math.min(elapsed + Math.min(now - (previous ?? now), 100), duration);
    previous = now;
    frame = elapsed < duration ? requestAnimationFrame(tick) : 0;
    render();
  }

  function play() {
    if (elapsed >= duration) elapsed = 0;
    previous = null;
    frame = requestAnimationFrame(tick);
    render();
  }

  button.addEventListener("click", () => (frame ? pause() : play()), { signal });
  progress.addEventListener("input", () => {
    elapsed = Number(progress.value);
    pause();
  }, { signal });

  // Start once, when the reader reaches the demo.
  const observer = new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting)) {
      observer.disconnect();
      if (!frame && elapsed >= duration) play();
    }
  }, { threshold: 0.3 });

  // The session keeps its final height, so the page does not move under the
  // reader while lines come and go.
  terminal.style.minHeight = `${terminal.offsetHeight}px`;
  observer.observe(demo);
  render();

  signal.addEventListener("abort", () => {
    observer.disconnect();
    cancelAnimationFrame(frame);
    outputs.forEach((output, index) => { output.innerHTML = complete[index]; });
    commands.forEach((command) => { delete command.dataset.state; });
    files.forEach((file) =>
      file.classList.remove("ezc-window--pending", "ezc-window--new"),
    );
    terminal.style.minHeight = "";
    controls.remove();
  });
}

// document$ emits on every page load, including instant navigation. Each
// emission stops the demo of the page being left before mounting the new one.
let demoLifetime = new AbortController();

document$.subscribe(() => {
  demoLifetime.abort();
  demoLifetime = new AbortController();
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  if (still.matches) return;

  const { signal } = demoLifetime;
  document
    .querySelectorAll(".ezc-demo")
    .forEach((demo) => mountCompileDemo(demo, signal));
  still.addEventListener("change", () => demoLifetime.abort(), { signal });
});
