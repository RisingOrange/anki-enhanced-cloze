import re
from copy import deepcopy
from typing import Dict, List, Optional, Tuple, Union

from aqt import mw
from aqt.gui_hooks import profile_did_open, sync_did_finish
from aqt.utils import askUser

from .config import conf
from .constants import (
    BACK_TEMPLATE_VERSION,
    MODEL_NAME,
    NOTE_TYPE_DIR,
    REQUIRED_FIELDS,
    UPDATE_MSG,
)
from .note_type.model import enhancedModel

try:
    from aqt.models import NotetypeDict  # pylint: disable = unused-import
except:  # noqa
    pass

from .compat import add_compatibility_aliases


def setup_maybe_update_model_on_startup() -> None:
    def on_profile_did_open():
        add_compatibility_aliases()

        if not mw.can_auto_sync():
            add_or_update_model()
        else:
            # add the function to the sync_did_finish hook
            # and remove it from the hook after sync
            # so it only gets called on the auto sync on opening Anki
            def fn():
                add_or_update_model()
                sync_did_finish.remove(fn)

            sync_did_finish.append(fn)

    profile_did_open.append(on_profile_did_open)


def _new_version_available() -> bool:
    return current_version() is None or current_version() < incoming_version()


def current_version() -> Optional[Tuple[int, ...]]:
    return version(mw.col.models.by_name(MODEL_NAME))


def incoming_version() -> Optional[Tuple[int, ...]]:
    return version(enhanced_cloze())


def version(note_type: "NotetypeDict") -> Optional[Tuple[int, ...]]:
    front = note_type["tmpls"][0]["qfmt"]
    m = re.match("<!-- VERSION (.+?) -->", front)
    if not m:
        return None

    return tuple(map(int, m.group(1).split(".")))


def set_version(front: str, version: Tuple[int, ...]) -> str:
    return re.sub(
        "<!-- VERSION (.+?) -->",
        f"<!-- VERSION {'.'.join(map(str, version))} -->",
        front,
    )


def add_or_update_model() -> None:
    model = mw.col.models.by_name(MODEL_NAME)
    if not model:
        mw.col.models.add(enhanced_cloze())
        return

    if not _new_version_available():
        return

    seperator = "<!-- ENHANCED_CLOZE -->"
    cur_front = model["tmpls"][0]["qfmt"]
    # Read this before changing the template: Anki can return the same dict again when a note type is looked up.
    cur_version = current_version()

    # Anki raises an error when saving a template that references a missing field.
    # Without a version or the separator the whole front template gets replaced, and that uses all fields.
    required_fields = (
        REQUIRED_FIELDS
        if cur_version is not None and seperator in cur_front
        else mw.col.models.field_names(enhanced_cloze())
    )
    field_names = mw.col.models.field_names(model)
    if any(field not in field_names for field in required_fields):
        return

    if cur_version is None:
        update_from_unnamed_version()
        return

    # for the front template, update the code part, the version number and the config on the front template,
    # keep the rest as it is so that users can customize the other parts of the template
    incoming_front = enhanced_cloze()["tmpls"][0]["qfmt"]

    cur_sep_m = re.search(seperator, cur_front)
    incoming_sep_m = re.search(seperator, incoming_front)
    if not cur_sep_m:
        print("Could not find seperator comment, replacing whole front template")
        model["tmpls"][0]["qfmt"] = incoming_front
    else:
        cur_before_sep = cur_front[: cur_sep_m.start()]
        incoming_after_sep = incoming_front[incoming_sep_m.end() :]
        new_front = f"{cur_before_sep}{seperator}{incoming_after_sep}"
        new_front = set_version(new_front, incoming_version())
        new_front = maybe_add_config_option(
            new_front,
            "animateScroll",
            "var animateScroll = true",
            "scrollToClozeOnToggle",
        )
        new_front = maybe_add_config_option(
            new_front,
            "showHintsForPseudoClozes",
            "var showHintsForPseudoClozes = true",
            "animateScroll",
        )
        new_front = maybe_add_config_option(
            new_front,
            "underlineRevealedPseudoClozes",
            "var underlineRevealedPseudoClozes = true",
            "showHintsForPseudoClozes",
        )
        new_front = maybe_add_config_option(
            new_front,
            "underlineRevealedGenuineClozes",
            "var underlineRevealedGenuineClozes = true",
            "underlineRevealedPseudoClozes",
        )
        new_front = maybe_add_config_option(
            new_front,
            "revealPseudoClozesByDefault",
            "var revealPseudoClozesByDefault = false",
            "underlineRevealedGenuineClozes",
        )
        new_front = maybe_add_config_option(
            new_front,
            "swapLeftAndRightBorderActions",
            "var swapLeftAndRightBorderActions = false",
            "revealPseudoClozesByDefault",
        )
        new_front = maybe_add_config_option(
            new_front,
            "showRevealAllButton",
            "var showRevealAllButton = true",
            "swapLeftAndRightBorderActions",
        )
        model["tmpls"][0]["qfmt"] = new_front

    # Keep the user's back template unless the add-on has changed it since their version.
    if cur_version < BACK_TEMPLATE_VERSION:
        model["tmpls"][0]["afmt"] = enhanced_cloze()["tmpls"][0]["afmt"]

    mw.col.models.update_dict(model)


def maybe_add_config_option(
    front: str, option_name: str, line_to_be_added: str, previous_option_name: str
) -> str:
    # hacky way to add options to the CONFIG, the CONFIG being the section of the front template
    # before the <!-- CONFIG END --> comment. If a user deleted that comment, it ends with the script that has
    # the previous option.
    # the text in to be added will be added after previous_option where previous_option
    # is the name of a configuration variable

    assert option_name in line_to_be_added

    config_m = re.match(r"([\w\W]*?)<!-- CONFIG END -->", front) or re.match(
        rf"([\w\W]*?\bvar +{previous_option_name}\b[\w\W]*?)</script>", front
    )
    if not config_m:
        return front

    config_str = config_m.group(1)

    if option_name in config_str:
        return front

    new_config_str = re.sub(
        f"(?<=\n)(.*)(var +{previous_option_name}.+)\n",
        rf"\1\2\n\1{line_to_be_added}\n",
        config_str,
    )
    result = f"{new_config_str}{front[len(config_str) :]}"
    return result


def update_from_unnamed_version() -> None:
    if not askUser(
        title="Enhanced Cloze",
        text=UPDATE_MSG,
        defaultno=True,
    ):
        return

    mm = mw.col.models
    model = mm.by_name(MODEL_NAME)

    def remove_field_if_exists(field_name, model):
        if field_name in mm.field_names(model):
            mm.remove_field(model, mm.field_map(model)[field_name][1])

    fields_to_remove = [f"Cloze{i}" for i in range(1, 51)]
    fields_to_remove.extend(
        [
            "data",
            "In-use Clozes",
        ]
    )

    for field in fields_to_remove:
        remove_field_if_exists(field, model)

    load_enhanced_cloze(model)
    mm.update(model)


def enhanced_cloze_for_reset(model: "NotetypeDict") -> "NotetypeDict":
    """Return the default note type, set up to replace the passed one without losing contents of notes."""
    default_model = enhanced_cloze()
    default_model["id"] = model["id"]
    default_model["flds"] = _fields_for_reset(model["flds"], default_model["flds"])
    return default_model


def _fields_for_reset(
    current_fields: List[Dict], default_fields: List[Dict]
) -> List[Dict]:
    """Return the default fields, followed by the custom fields of the user.

    Anki fills each field with the content of the field that had the position `ord` before the change.
    It adds fields without an `ord` as empty fields and deletes the content of fields that are left out.
    """
    # Anki treats field names that only differ in case as the same name
    default_names = [field["name"].lower() for field in default_fields]
    sources = {field["name"].lower(): field for field in current_fields}
    for default_name, field in zip(default_names, current_fields):
        name = field["name"].lower()
        # An unknown field in the position of a missing default field is most likely that field, renamed.
        # Cloze99 is excluded because the add-on overwrites its content.
        if (
            default_name not in sources
            and default_name != "cloze99"
            and name not in default_names
        ):
            sources[default_name] = sources.pop(name)

    result = []
    for default_field in default_fields:
        source = sources.pop(default_field["name"].lower(), {})
        kept = {key: source[key] for key in ("ord", "id") if key in source}
        result.append({**default_field, "ord": None, **kept})

    return result + list(sources.values())


def enhanced_cloze() -> "NotetypeDict":
    result = deepcopy(enhancedModel)
    load_enhanced_cloze(result)
    return result


def load_enhanced_cloze(note_type: "NotetypeDict") -> None:
    front_path = NOTE_TYPE_DIR / "Enhanced_Cloze_Front_Side.html"
    css_path = NOTE_TYPE_DIR / "Enhanced_Cloze_CSS.css"
    back_path = NOTE_TYPE_DIR / "Enhanced_Cloze_Back_Side.html"

    with open(front_path) as f:
        front = f.read()
    with open(back_path) as f:
        back = f.read()
    with open(css_path) as f:
        styling = f.read()

    note_type["tmpls"][0]["qfmt"] = front
    note_type["tmpls"][0]["afmt"] = back
    note_type["css"] = styling


def update_model_options_with_config_values() -> None:
    # Create a string with the config variables and their values as javascript variables
    conf_lines = []
    for key in conf:
        value = conf[key]
        if isinstance(value, str):
            value = f'"{value}"'
        elif isinstance(value, bool):
            value = "true" if value else "false"
        conf_lines.append(f"var {key}={value}")
    conf_str = "\n".join(conf_lines)

    # Update the front template with the config variables
    model = mw.col.models.by_name(MODEL_NAME)
    front = model["tmpls"][0]["qfmt"]
    front = re.sub(
        r"<script>[\w\W]*?</script>(?=\n<!-- CONFIG END -->)",
        f"<script>\n{conf_str}\n</script>",
        front,
    )
    assert conf_str in front, "Could not update note type options"
    model["tmpls"][0]["qfmt"] = front

    mw.col.models.update_dict(model)


def config_values_from_model() -> Dict[str, Union[str, bool]]:
    """Get the config values from the javascript variables on the model's front template"""
    front = mw.col.models.by_name(MODEL_NAME)["tmpls"][0]["qfmt"]
    config_m = re.search(r"([\w\W]*?)<!-- CONFIG END -->", front)
    config_str = config_m.group(1)
    config_lines = config_str.split("\n")
    config_lines = [
        stripped_line
        for line in config_lines
        if (stripped_line := line.strip()).startswith("var")
    ]
    result = {}
    for line in config_lines:
        m = re.match(r"var +(.+?) *= *(.+)", line)
        if not m:
            continue
        key, value = m.groups()
        if value == "true":
            value = True
        elif value == "false":
            value = False
        elif value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        result[key] = value

    return result
