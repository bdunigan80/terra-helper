import json
import os
import re
import shutil
import subprocess

from .common import WizardError, ask, choose, data, literal, provider, settings


def cli(command, *args):
    executable = shutil.which(command)
    if executable is None:
        raise WizardError(f"Install and sign in to the {command} CLI first.")
    # Windows can dispatch a batch launcher through cmd.exe.
    if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
        if any(not re.fullmatch(r"[A-Za-z0-9_./:@,=-]+", arg) for arg in args):
            raise WizardError(f"An argument cannot be passed safely to the Windows {command} launcher.")
    env = {**os.environ, "AWS_PAGER": "", "AWS_CLI_AUTO_PROMPT": "off"}
    try:
        response = subprocess.run(
            [executable, *args, "--output", "json"], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120,
        )
        return json.loads(response.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        raise WizardError(f"{command} {' '.join(args[:2])} failed. Check CLI login and read permissions.") from None


def output_ids(**references):
    body = "\n".join(f"    {key} = {reference}.id" for key, reference in references.items())
    return f'output "deployment_inputs" {{\n  value = {{\n{body}\n  }}\n}}\n'


def aws():
    region = ask("AWS region")
    if not re.fullmatch(r"[a-z0-9-]+", region):
        raise WizardError("Enter an AWS region code.")
    profile = ask("AWS CLI profile [use current credentials]", optional=True)
    if profile and not re.fullmatch(r"[\w.@-]+", profile):
        raise WizardError("Enter an AWS profile name using letters, numbers, underscores, dots, @ or hyphens.")
    args = ["--region", region]
    if profile:
        args.extend(("--profile", profile))
    account = cli("aws", "sts", "get-caller-identity", *args)["Account"]
    vpc = choose(f"VPC in AWS account {account}", cli("aws", "ec2", "describe-vpcs", *args)["Vpcs"],
                 lambda row: f"{row['VpcId']} ({row['CidrBlock']})")
    subnet = choose("Subnet", cli(
        "aws", "ec2", "describe-subnets", *args, "--filters", f"Name=vpc-id,Values={vpc['VpcId']}",
    )["Subnets"], lambda row: f"{row['SubnetId']} ({row['AvailabilityZone']}, {row['CidrBlock']})")
    image = choose("Account-owned AMI", cli(
        "aws", "ec2", "describe-images", *args, "--owners", "self", "--filters", "Name=state,Values=available",
    )["Images"], lambda row: f"{row.get('Name', 'Unnamed')} ({row['ImageId']})")
    body = settings(region=region, **({"profile": profile} if profile else {}))
    body += f'\n  allowed_account_ids = [{literal(account)}]'
    result = provider("aws", "hashicorp/aws", "~> 6.0", body)
    result += data("aws_vpc", "selected", {"id": vpc["VpcId"]})
    result += data("aws_subnet", "selected", {"id": subnet["SubnetId"]})
    result += (
        'data "aws_ami" "selected" {\n'
        f'  owners = [{literal(account)}]\n\n'
        '  filter {\n'
        '    name   = "image-id"\n'
        f'    values = [{literal(image["ImageId"])}]\n'
        '  }\n'
        '}\n\n'
    )
    return result + output_ids(vpc="data.aws_vpc.selected", subnet="data.aws_subnet.selected",
                               image="data.aws_ami.selected")


def azure():
    subscription = choose("Azure subscription", cli("az", "account", "list"),
                          lambda row: f"{row['name']} ({row['id']})")
    scope = ("--subscription", subscription["id"])
    vnet = choose("Virtual network", cli("az", "network", "vnet", "list", *scope),
                  lambda row: f"{row['name']} ({row['resourceGroup']}, {row['location']})")
    subnet = choose("Subnet", vnet.get("subnets", []), lambda row: row["name"])
    gallery = choose("Azure Compute Gallery", cli("az", "sig", "list", *scope),
                     lambda row: f"{row['name']} ({row['resourceGroup']})")
    gallery_args = (*scope, "--resource-group", gallery["resourceGroup"], "--gallery-name", gallery["name"])
    image = choose("Gallery image definition", cli("az", "sig", "image-definition", "list", *gallery_args),
                   lambda row: row["name"])
    versions = cli("az", "sig", "image-version", "list", *gallery_args,
                   "--gallery-image-definition", image["name"])
    region = vnet["location"].replace(" ", "").casefold()
    version = choose("Gallery image version replicated to the network region", (
        row for row in versions if any(
            target["name"].replace(" ", "").casefold() == region
            for target in row.get("publishingProfile", {}).get("targetRegions", [])
        )
    ), lambda row: row["name"])
    result = provider("azurerm", "hashicorp/azurerm", "~> 4.0",
                      settings(subscription_id=subscription["id"], resource_provider_registrations="none")
                      + "\n  features {}")
    result += data("azurerm_subnet", "selected", {
        "name": subnet["name"],
        "virtual_network_name": vnet["name"],
        "resource_group_name": vnet["resourceGroup"],
    })
    result += data("azurerm_shared_image_version", "selected", {
        "name": version["name"], "image_name": image["name"], "gallery_name": gallery["name"],
        "resource_group_name": gallery["resourceGroup"],
    })
    return result + output_ids(subnet="data.azurerm_subnet.selected", image="data.azurerm_shared_image_version.selected")
