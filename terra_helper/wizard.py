"""Platform dispatch and Terraform formatting shared by both interfaces."""

import subprocess

from . import cloud, proxmox, vsphere
from .common import WizardError


PLATFORMS = {
    "VMware vSphere (vCenter-managed ESXi)": vsphere.run,
    "Proxmox VE": proxmox.run,
    "Amazon Web Services": cloud.aws,
    "Microsoft Azure": cloud.azure,
}


def format_configuration(configuration):
    try:
        formatted = subprocess.run(
            ["terraform", "fmt", "-"], input=configuration.encode("utf-8"),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=15,
        )
        return formatted.stdout.decode("utf-8")
    except FileNotFoundError:
        return configuration
    except subprocess.SubprocessError:
        raise WizardError("Terraform could not format the generated configuration.") from None
