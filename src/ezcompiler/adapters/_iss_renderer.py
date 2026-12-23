# ///////////////////////////////////////////////////////////////
# ISS_RENDERER - Jinja2 rendering of Inno Setup scripts
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
ISS renderer - Renders an Inno Setup .iss script from an InstallerConfig.

Shared by the build pipeline (ephemeral mode) and the ``generate iss``
command (standalone mode). Knows nothing about ISCC.

Jinja2 delimiters are customized because the defaults collide head-on with
Inno syntax: ``{#`` opens a Jinja comment, which would swallow the rest of a
file containing ``{#MyAppName}``, and ``{{`` opens an expression, which the
AppId line ``{{{#MyAppName}...}`` would trigger.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
import re
import uuid
from collections.abc import Sequence
from pathlib import Path

import jinja2
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from ..shared import InstallerConfig
from ..shared.exceptions import InstallerRenderError

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_TEMPLATE_DIR = Path(__file__).parent.parent / "assets" / "templates" / "installer"
_TEMPLATE_NAME = "setup.iss.jinja"

# Fixed namespace so a project's AppId is stable across builds and machines.
_APP_ID_NAMESPACE = uuid.UUID("6f1d5a4e-8c2b-4f7a-9e3d-1b5c7a9e0f42")

# Label of the "addtopath" task per Inno language. A language missing here falls
# back to English.
_PATH_TASK_MESSAGES = {
    "brazilianportuguese": "Adicionar as ferramentas de linha de comando ao PATH",
    "bulgarian": "Добавяне на инструментите за командния ред към PATH",
    "catalan": "Afegeix les eines de línia d'ordres al PATH",
    "czech": "Přidat nástroje příkazového řádku do proměnné PATH",
    "danish": "Føj kommandolinjeværktøjerne til PATH",
    "dutch": "Opdrachtregelprogramma's toevoegen aan PATH",
    "english": "Add the command-line tools to PATH",
    "finnish": "Lisää komentorivityökalut PATH-muuttujaan",
    "french": "Ajouter les outils en ligne de commande au PATH",
    "german": "Befehlszeilentools zum PATH hinzufügen",
    "hebrew": "הוסף את כלי שורת הפקודה ל-PATH",
    "hungarian": "Parancssori eszközök hozzáadása a PATH változóhoz",
    "icelandic": "Bæta skipanalínutólunum við PATH",
    "italian": "Aggiungi gli strumenti da riga di comando al PATH",
    "japanese": "コマンドライン ツールを PATH に追加する",
    "norwegian": "Legg til kommandolinjeverktøyene i PATH",
    "polish": "Dodaj narzędzia wiersza polecenia do zmiennej PATH",
    "portuguese": "Adicionar as ferramentas de linha de comandos ao PATH",
    "russian": "Добавить инструменты командной строки в PATH",
    "slovak": "Pridať nástroje príkazového riadka do premennej PATH",
    "slovenian": "Dodaj orodja ukazne vrstice v PATH",
    "spanish": "Agregar las herramientas de línea de comandos al PATH",
    "turkish": "Komut satırı araçlarını PATH'e ekle",
    "ukrainian": "Додати інструменти командного рядка до PATH",
}

# Question of the uninstaller about ``uninstall_user_data``, followed by the
# folders. Same fallback.
_USER_DATA_MESSAGES = {
    "brazilianportuguese": "Excluir também seus dados pessoais (configurações, arquivos salvos)? Esta ação não pode ser desfeita.",
    "bulgarian": "Да се изтрият ли и личните ви данни (настройки, запазени файлове)? Това действие е необратимо.",
    "catalan": "Voleu suprimir també les vostres dades personals (configuració, fitxers desats)? Aquesta acció no es pot desfer.",
    "czech": "Odstranit také vaše osobní data (nastavení, uložené soubory)? Tuto akci nelze vrátit zpět.",
    "danish": "Vil du også slette dine personlige data (indstillinger, gemte filer)? Handlingen kan ikke fortrydes.",
    "dutch": "Ook uw persoonlijke gegevens verwijderen (instellingen, opgeslagen bestanden)? Dit kan niet ongedaan worden gemaakt.",
    "english": "Also delete your personal data (settings, saved files)? This cannot be undone.",
    "finnish": "Poistetaanko myös henkilökohtaiset tietosi (asetukset, tallennetut tiedostot)? Toimintoa ei voi kumota.",
    "french": "Supprimer aussi vos données personnelles (paramètres, fichiers enregistrés) ? Cette action est irréversible.",
    "german": "Auch Ihre persönlichen Daten (Einstellungen, gespeicherte Dateien) löschen? Dies kann nicht rückgängig gemacht werden.",
    "hebrew": "למחוק גם את הנתונים האישיים שלך (הגדרות, קבצים שמורים)? לא ניתן לבטל פעולה זו.",
    "hungarian": "Törli a személyes adatait is (beállítások, mentett fájlok)? Ez a művelet nem vonható vissza.",
    "icelandic": "Eyða einnig persónulegum gögnum þínum (stillingum, vistuðum skrám)? Ekki er hægt að afturkalla þetta.",
    "italian": "Eliminare anche i dati personali (impostazioni, file salvati)? L'operazione non può essere annullata.",
    "japanese": "個人データ (設定、保存したファイル) も削除しますか? この操作は元に戻せません。",
    "norwegian": "Vil du også slette dine personlige data (innstillinger, lagrede filer)? Dette kan ikke angres.",
    "polish": "Czy usunąć także dane osobiste (ustawienia, zapisane pliki)? Tej operacji nie można cofnąć.",
    "portuguese": "Eliminar também os seus dados pessoais (definições, ficheiros guardados)? Esta ação não pode ser anulada.",
    "russian": "Удалить также ваши личные данные (настройки, сохранённые файлы)? Это действие нельзя отменить.",
    "slovak": "Odstrániť aj vaše osobné údaje (nastavenia, uložené súbory)? Túto akciu nemožno vrátiť späť.",
    "slovenian": "Želite izbrisati tudi svoje osebne podatke (nastavitve, shranjene datoteke)? Tega dejanja ni mogoče razveljaviti.",
    "spanish": "¿Eliminar también sus datos personales (configuración, archivos guardados)? Esta acción no se puede deshacer.",
    "turkish": "Kişisel verileriniz de (ayarlar, kaydedilmiş dosyalar) silinsin mi? Bu işlem geri alınamaz.",
    "ukrainian": "Видалити також ваші особисті дані (налаштування, збережені файли)? Цю дію не можна скасувати.",
}

_FORBIDDEN_IN_ISS = ('"', "\n", "\r", "\t")
_VERSION_QUAD_RE = re.compile(r"\d+(?:\.\d+)*")

# ///////////////////////////////////////////////////////////////
# FUNCTIONS
# ///////////////////////////////////////////////////////////////


def escape_iss(value: str) -> str:
    """Escape a value for safe interpolation into an Inno Setup script.

    Only ``{`` is special in Inno syntax: it introduces a constant (e.g.
    ``{app}``), and ``{{`` is the documented escape for a literal brace.
    ``}`` has no special meaning and is emitted as-is; doubling it would
    produce a spurious extra closing brace in the rendered script. Also
    rejects characters that would truncate or split the generated directive.
    """
    for character in _FORBIDDEN_IN_ISS:
        if character in value:
            raise ValueError(f"invalid character {character!r} in {value!r}")
    return value.replace("{", "{{")


def resolve_app_id(app_id: str | None, company_name: str, project_name: str) -> str:
    """Return the explicit ``app_id``, or derive a stable one deterministically.

    The derived id is a UUID5 keyed by company and project name, so it stays
    identical across builds and machines instead of varying per version.
    """
    if app_id:
        return app_id
    derived = uuid.uuid5(_APP_ID_NAMESPACE, f"{company_name}\x00{project_name}")
    return "{" + str(derived).upper() + "}"


def sanitize_version_info(version: str) -> str:
    """Coerce ``version`` into the numeric quadruplet Inno's VersionInfoVersion needs.

    Locates the leading run of dot-separated digits (ignoring a leading
    ``v`` and any trailing pre-release/build suffix), drops leading zeros
    via ``int()``, and pads or truncates to exactly four components.
    """
    match = _VERSION_QUAD_RE.search(version)
    if not match:
        raise ValueError(f"cannot derive a version quadruplet from {version!r}")
    components = [str(int(number)) for number in match.group().split(".")[:4]]
    components += ["0"] * (4 - len(components))
    return ".".join(components)


def build_environment() -> Environment:
    """Build the Jinja2 environment used to render Inno Setup scripts.

    Uses custom delimiters (``<% %>`` / ``<< >>`` / ``<# #>``) because the
    defaults collide with Inno Setup's own ``{#`` and ``{{`` syntax.
    """
    env = Environment(  # nosec B701 - .iss is not HTML; escape_iss handles safety
        loader=FileSystemLoader(_TEMPLATE_DIR),
        undefined=StrictUndefined,
        autoescape=False,  # noqa: S701 - .iss is not HTML; escape_iss handles safety
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
        block_start_string="<%",
        block_end_string="%>",
        variable_start_string="<<",
        variable_end_string=">>",
        comment_start_string="<#",
        comment_end_string="#>",
    )
    env.filters["iss"] = escape_iss
    return env


def render_iss(
    config: InstallerConfig,
    *,
    project_name: str,
    company_name: str,
    icon: str,
    standalone: bool,
    main_exe: str = "",
    shortcuts: Sequence[tuple[str, str]] = (),
    path_task: bool = False,
) -> str:
    """Render the .iss script for ``config``.

    Deliberately excludes ``version``, ``bundle_dir``, ``output_dir`` and
    ``main_exe``: those volatile values reach ISCC as ``/D`` command-line
    defines (Task 5), so the rendered script stays committable and never
    bakes in a stale build. ``main_exe`` here is only the default of a
    standalone script.

    A project with several executables adds ``shortcuts`` (Start menu name,
    executable file name) next to the main one, and ``path_task`` offers an
    unchecked "Add to PATH" task for its command-line executables.
    """
    env = build_environment()
    _validate_escaped_fields(config, project_name, company_name, icon)
    for shortcut_name, shortcut_exe in shortcuts:
        for label, value in (
            ("shortcut name", shortcut_name),
            ("executable", shortcut_exe),
        ):
            try:
                escape_iss(value)
            except ValueError as exc:
                raise InstallerRenderError(f"invalid {label} {value!r}: {exc}") from exc
    try:
        template = env.get_template(_TEMPLATE_NAME)
        app_id = resolve_app_id(config.app_id, company_name, project_name)
        return template.render(
            config=config,
            project_name=project_name,
            company_name=company_name,
            icon=icon,
            standalone=standalone,
            app_id=app_id,
            main_exe=main_exe,
            shortcuts=list(shortcuts),
            path_task=path_task and not config.add_to_path,
            path_task_messages=_PATH_TASK_MESSAGES,
            user_data=_user_data_literals(config),
            user_data_messages=_USER_DATA_MESSAGES,
        )
    except jinja2.TemplateError as exc:
        raise InstallerRenderError(f"failed to render .iss template: {exc}") from exc


def _user_data_literals(config: InstallerConfig) -> list[str]:
    """Folders the uninstaller offers to delete, as Pascal string contents."""
    if not config.uninstall_user_data_prompt:
        return []
    return [
        entry.replace("/", "\\").replace("'", "''")
        for entry in config.uninstall_user_data
    ]


def _validate_escaped_fields(
    config: InstallerConfig, project_name: str, company_name: str, icon: str
) -> None:
    """Run every value the template passes through the ``iss`` filter
    through ``escape_iss`` up front, so a rejected character can be
    reported against the field that carries it instead of a generic
    template-rendering failure.

    Raises:
        InstallerRenderError: If a field contains a character ``escape_iss``
            rejects (quote, newline, tab, or carriage return).
    """
    fields: dict[str, str] = {
        "project_name": project_name,
        "company_name": company_name,
        "start_menu_group": config.start_menu_group or project_name,
        "compression": config.compression,
    }
    if config.publisher_url:
        fields["publisher_url"] = config.publisher_url
    if config.support_url:
        fields["support_url"] = config.support_url
    if config.updates_url:
        fields["updates_url"] = config.updates_url
    if config.license_file:
        fields["license_file"] = str(config.license_file)
    if icon:
        fields["icon"] = icon
    if config.path_task_description:
        fields["path_task_description"] = config.path_task_description
    if config.sign_tool_name:
        fields["sign_tool_name"] = config.sign_tool_name

    for field_name, value in fields.items():
        try:
            escape_iss(value)
        except ValueError as exc:
            raise InstallerRenderError(
                f"invalid value for field {field_name!r}: {exc}"
            ) from exc
