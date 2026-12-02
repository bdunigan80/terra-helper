# Terra Helper

Terra Helper is an interactive Python CLI for Windows, Linux, and macOS. It reads existing infrastructure inventory, asks you to choose the deployment inputs, and writes a Terraform `.tf` file. The wizard never runs `terraform apply` or writes provider credentials to the generated configuration.

## Graphical wizard

From the source directory, start the local browser interface with Python 3.11 or later.

```sh
python3 -m terra_helper --gui
```

On Windows, use `py -3 -m terra_helper --gui`. Select a platform, follow the prompts, then review and download the generated `main.tf`. Your browser controls the download location. The interface runs on your computer and uses the same provider requirements as the terminal wizard. Stop it with Ctrl+C in the terminal.

## Install and run from the terminal

Install Python 3.11 or later. Install Terraform for the generated project. From this source directory, install the CLI. The `vsphere` extra is only required for VMware.

```sh
python -m pip install ".[vsphere]"
terra-helper --output main.tf
```

Use `python3` on systems where that is the Python command, or `py -3` on Windows. A Python virtual environment is recommended. You can also run `python -m terra_helper` directly from the source directory. Choose an existing output directory dedicated to the generated Terraform project. The CLI refuses to overwrite existing files.

## Platform workflows

| Platform | Discovery | Generated configuration |
| --- | --- | --- |
| VMware vSphere | vCenter datacenters, ESXi clusters, writable datastores, accessible VM networks, and compatible inventory templates | Provider, data lookups, and a full VM clone |
| Proxmox VE | Online cluster nodes, destination storage and bridges, and QEMU templates across online nodes | Provider and a same-node or cross-node full VM clone |
| AWS | VPCs and subnets in the selected region, and available account-owned AMIs | Provider, data lookups, and deployment input IDs |
| Azure | Subscription, virtual network and subnet, Compute Gallery image and version configured for replication to the network region | Provider, data lookups, and deployment input IDs |

### VMware vSphere

Connect to vCenter using a hostname or IPv4 address. Use a vCenter account with read access to the datacenter, cluster, hosts, datastores, networks, and templates. An administrator account works, and discovery can also use a read-only account with sufficient inventory visibility. The CLI accepts `VSPHERE_USER` and `VSPHERE_PASSWORD`, or prompts for them with the password hidden. Configure those variables in the Terraform shell as well. Cloning requires additional permissions.

The generated clone supports one SCSI controller, flat VMDKs, and one selected network shared by the template's NICs. If the selected inventory is accessible only from a subset of connected hosts outside maintenance mode, the wizard asks which eligible host to target. This workflow uses vCenter-managed ESXi and VM inventory templates.

### Proxmox VE

Provide the HTTPS API endpoint and an API token in `user@realm!token=secret` form. Set `PROXMOX_VE_API_TOKEN` or enter the token in the visible GUI field or hidden terminal prompt. The token needs read access to discovery endpoints, including node network configuration. The Terraform token also needs clone, VM, storage, and network privileges. The starter clone config specifies one network adapter on the chosen bridge. Review the planned network and guest settings for the template before applying.

Use the HTTPS endpoint of either online cluster member. Choose the destination node, then its datastore and bridge. The template menu shows the VM ID and source node for each visible QEMU template on an online member. For a cross-node clone, the generated configuration sets the template's source node and uses the selected destination storage. Templates on local storage may be cloned on the source node first and then migrated by the provider. Make sure the Terraform credentials have the required access on both nodes.

In the GUI, the inventory screen shows all eligible storage, bridges, and templates together. Choose one of each to generate a single-VM starter configuration. The storage list includes free space and whether storage is shared when Proxmox reports those fields.

If the storage menu is empty, check **Datacenter → Storage** in Proxmox. The storage must allow **Disk image** content, be enabled for the destination node, and be active. Proxmox also filters storage inventory by permissions. Grant the discovery account `Datastore.Audit` on the relevant `/storage/<storage-id>` paths and check the token ACL if privilege separation is enabled.

TLS certificate verification is enabled by default for VMware and Proxmox. If the server uses a private CA, install its root certificate in the local trust store.

The Proxmox wizard offers four TLS modes, with a circled **i** beside the choices:

- **Default verification** uses Python's trusted certificates, including an existing `SSL_CERT_FILE` setting.
- **Operating system trust** uses your computer's certificate store. If your browser already trusts Caddy, this can avoid exporting a certificate. Install this option with `python3 -m pip install ".[system-trust]"` in your Python environment.
- **Root CA file** loads the public PEM certificate from a path on the computer running the wizard.
- **Skip verification** disables identity verification for discovery and the generated Terraform provider. Use this only on a trusted lab network.

You can also use a trusted PEM with **Default verification** on macOS or Linux:

```sh
SSL_CERT_FILE="$HOME/Downloads/caddy-root.crt" python3 -m terra_helper --gui
```

Verified modes keep `insecure = false` in Terraform. Terraform runs separately and needs to trust the endpoint on the machine where it runs.

### AWS and Azure

For AWS, install AWS CLI v2 and authenticate before running the wizard. For a named profile, the generated provider uses the same profile. It also checks that Terraform authenticates to the account used for discovery.

For Azure, install Azure CLI and run `az login` before running the wizard. Select a subscription with a virtual network and an accessible Compute Gallery with a suitable image version.

The cloud configurations expose `deployment_inputs` with the selected IDs for use when adding a VM resource or module.

## Validate and preview

From the directory containing the generated file:

```sh
terraform init
terraform validate
```

For VMware or Proxmox, preview a clone with:

```sh
terraform plan -var="vm_name=example-vm"
```

For AWS or Azure, run `terraform plan` to preview the selected deployment inputs. Terraform needs provider credentials and connectivity to resolve the generated lookups.
# terra-helper
