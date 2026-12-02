import getpass
import json
import re
import warnings
from contextvars import ContextVar


class WizardError(Exception):
    pass


# Each GUI worker supplies its own prompt handler. Terminal callers use the defaults.
prompt_handler = ContextVar("prompt_handler", default=None)


def ask(label, *, optional=False):
    if handler := prompt_handler.get():
        return handler("optional" if optional else "text", label).strip()
    if optional:
        return input(f"{label}: ").strip()
    while True:
        if value := input(f"{label}: ").strip():
            return value


def secret(label, *, visible_in_gui=False):
    if handler := prompt_handler.get():
        return handler("visible_secret" if visible_in_gui else "secret", label)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(f"{label}: ")
        except getpass.GetPassWarning:
            raise WizardError("Run this wizard in an interactive terminal.") from None


def choose(label, items, display=str, *, help_text=None):
    items = sorted(((display(item), item) for item in items), key=lambda entry: entry[0].casefold())
    if not items:
        raise WizardError(f"No options found for {label}. Check inventory and read permissions.")
    if handler := prompt_handler.get():
        metadata = {"help_text": help_text} if help_text else {}
        index = handler("choice", label, [name for name, _ in items], **metadata)
        return items[index][1]
    print(f"\n{label}")
    if help_text:
        print(help_text)
    for i, (name, _) in enumerate(items, 1):
        print(f"  {i}. {name}")
    while True:
        try:
            selected = int(input("Selection: "))
        except ValueError:
            selected = 0
        if 1 <= selected <= len(items):
            return items[selected - 1][1]
        print(f"Enter a number from 1 to {len(items)}.")


def choose_inventory(label, groups):
    if not (handler := prompt_handler.get()):
        return tuple(choose(title, items, display) for title, items, display in groups)

    options = {}
    for title, items, display in groups:
        entries = sorted(((display(item), item) for item in items), key=lambda entry: entry[0].casefold())
        if not entries:
            raise WizardError(f"No options found for {title}. Check inventory and read permissions.")
        options[title] = entries
    indices = handler("inventory", label, [
        {"label": title, "options": [name for name, _ in entries]} for title, entries in options.items()
    ])
    return tuple(entries[index][1] for entries, index in zip(options.values(), indices, strict=True))


def confirm(label):
    if handler := prompt_handler.get():
        return handler("confirm", label)
    return input(f"{label} [y/N]: ").strip().lower() in ("y", "yes")


def literal(value):
    if isinstance(value, str):
        value = value.replace("${", "$${").replace("%{", "%%{")
    encoded = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        return re.sub(r"\\.", lambda match: {
            r"\b": r"\u0008", r"\f": r"\u000c",
        }.get(match[0], match[0]), encoded)
    return encoded


def settings(**attrs):
    width = max(map(len, attrs))
    return "\n".join(f"  {key:<{width}} = {literal(value)}" for key, value in attrs.items())


def data(kind, name, attrs, links=None):
    lines = [settings(**attrs)] if attrs else []
    lines.extend(f"  {key} = {value}" for key, value in (links or {}).items())
    body = "\n".join(lines)
    return f'data "{kind}" "{name}" {{\n{body}\n}}\n\n'


def provider(name, source, version, body):
    return f'''terraform {{
  required_version = ">= 1.5"

  required_providers {{
    {name} = {{
      source  = "{source}"
      version = "{version}"
    }}
  }}
}}

provider "{name}" {{
{body}
}}

'''
