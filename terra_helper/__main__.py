import argparse
import sys
from pathlib import Path

from .common import WizardError, choose
from .wizard import PLATFORMS, format_configuration


def main():
    parser = argparse.ArgumentParser(description="Discover inventory and generate Terraform configuration.")
    parser.add_argument("--output", type=Path, default=Path("main.tf"), help="New .tf file to create")
    parser.add_argument("--gui", action="store_true", help="Open the graphical wizard in a local browser")
    args = parser.parse_args()
    if args.gui:
        from .gui import main as gui_main

        return gui_main()

    try:
        if args.output.suffix != ".tf":
            raise WizardError("The output file must end in .tf.")
        if args.output.exists():
            raise WizardError(f"{args.output} already exists. Choose a different --output path.")
        if not args.output.parent.is_dir():
            raise WizardError("The output directory must already exist.")
        platform = choose("Terraform platform", PLATFORMS)
        configuration = PLATFORMS[platform]()
        configuration = format_configuration(configuration)
        with args.output.open("x", encoding="utf-8", newline="\n") as target:
            target.write(configuration)
        print(f"\nCreated {args.output.resolve()}")
        print("Run terraform init and terraform validate from the output directory.")
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\nCanceled.", file=sys.stderr)
        return 130
    except (WizardError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
