import os
import re
import ssl
from contextlib import suppress

from .common import WizardError, ask, choose, confirm, data, provider, secret, settings


def inventory_path(obj):
    parts = []
    while obj.parent is not None:
        parts.append(obj.name.replace("/", "%2f"))
        obj = obj.parent
    return "/" + "/".join(reversed(parts))


def inventory(content, root, kind):
    view = content.viewManager.CreateContainerView(root, [kind], True)
    try:
        return list(view.view)
    finally:
        view.Destroy()


def configuration(server, insecure, dc, cluster, store, network, template, disk_count, nic_count, secure_boot, host_name=None):
    result = provider("vsphere", "vmware/vsphere", "~> 2.14", settings(
        vsphere_server=server, allow_unverified_ssl=insecure,
    ))
    result += data("vsphere_datacenter", "selected", {"name": dc})
    for kind, name, path in (
        ("compute_cluster", "selected", cluster),
        ("datastore", "selected", store),
        ("network", "selected", network),
        ("virtual_machine", "template", template),
    ):
        result += data(f"vsphere_{kind}", name, {"name": path}, {
            "datacenter_id": "data.vsphere_datacenter.selected.id",
        })
    if host_name:
        result += data("vsphere_host", "selected", {"name": host_name}, {
            "datacenter_id": "data.vsphere_datacenter.selected.id",
        })
    result += '''variable "vm_name" {
  type        = string
  description = "Name of the VM to clone"
}

resource "vsphere_virtual_machine" "vm" {
  name               = var.vm_name
  resource_pool_id   = data.vsphere_compute_cluster.selected.resource_pool_id
  datastore_id       = data.vsphere_datastore.selected.id
  num_cpus           = data.vsphere_virtual_machine.template.num_cpus
  memory             = data.vsphere_virtual_machine.template.memory
  guest_id           = data.vsphere_virtual_machine.template.guest_id
  scsi_type          = data.vsphere_virtual_machine.template.scsi_type
  firmware           = data.vsphere_virtual_machine.template.firmware
'''
    result += settings(efi_secure_boot_enabled=secure_boot) + "\n"
    if host_name:
        result += "  host_system_id = data.vsphere_host.selected.id\n"
    for index in range(nic_count):
        result += f'''
  network_interface {{
    network_id   = data.vsphere_network.selected.id
    adapter_type = data.vsphere_virtual_machine.template.network_interface_types[{index}]
  }}
'''
    for index in range(disk_count):
        disk = f"data.vsphere_virtual_machine.template.disks[{index}]"
        result += f'''
  disk {{
    label            = "disk{index}"
    unit_number      = {index}
    size             = {disk}.size
    thin_provisioned = {disk}.thin_provisioned
    eagerly_scrub    = {disk}.eagerly_scrub
  }}
'''
    return result + '''
  clone {
    template_uuid = data.vsphere_virtual_machine.template.id
  }
}
'''


def discover(content, vim):
    dc = choose("Datacenter", inventory(content, content.rootFolder, vim.Datacenter), inventory_path)
    cluster = choose("Cluster", inventory(content, dc.hostFolder, vim.ClusterComputeResource), inventory_path)
    hosts = [
        host for host in cluster.host
        if host.runtime.connectionState == "connected" and not host.runtime.inMaintenanceMode
    ]
    mounts = {}

    def usable_store(store):
        if not store.summary.accessible or store.summary.maintenanceMode not in (None, "normal"):
            return False
        mounts[store] = {
            mount.key for mount in store.host
            if mount.mountInfo.accessible and mount.mountInfo.mounted
            and mount.mountInfo.accessMode == "readWrite"
        }.intersection(hosts)
        return bool(mounts[store])

    store = choose("Writable datastore", filter(usable_store, cluster.datastore), inventory_path)
    networks = {
        network for host in mounts[store] for network in host.network
        if network.summary.accessible
    }
    network = choose("VM network", networks, inventory_path)
    eligible_hosts = mounts[store].intersection(network.host)
    device = vim.vm.device

    def template_layout(vm):
        config = vm.config
        if not config or not config.template or config.hardware is None:
            return None
        template_hosts = {host for host in eligible_hosts if set(host.datastore).issuperset(vm.datastore)}
        if not template_hosts:
            return None
        devices = config.hardware.device
        disks = [item for item in devices if isinstance(item, device.VirtualDisk)]
        nics = [item for item in devices if isinstance(item, device.VirtualEthernetCard)]
        controllers = [item for item in devices if isinstance(item, device.VirtualSCSIController)]
        # The generated starter uses a single SCSI controller and one network for every NIC.
        if disks and nics and len(disks) <= 15 and len(controllers) == 1 and all(
            disk.controllerKey == controllers[0].key and isinstance(disk.backing, device.VirtualDisk.FlatVer2BackingInfo)
            for disk in disks
        ) and not any(isinstance(item, device.VirtualTPM) for item in devices):
            secure_boot = bool(getattr(config.bootOptions, "efiSecureBootEnabled", False))
            return len(disks), len(nics), secure_boot, template_hosts
        return None

    layouts = {}
    for vm in inventory(content, dc.vmFolder, vim.VirtualMachine):
        if layout := template_layout(vm):
            layouts[vm] = layout
    template = choose("Compatible VM template", layouts, inventory_path)
    disk_count, nic_count, secure_boot, template_hosts = layouts[template]
    host_name = None
    if template_hosts != set(hosts):
        host = choose("Deployment host with access to all selected resources", template_hosts, inventory_path)
        host_name = inventory_path(host)
    return (*map(inventory_path, (dc, cluster, store, network, template)),
            disk_count, nic_count, secure_boot, host_name)


def run():
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim, vmodl
    except ImportError:
        raise WizardError('Install VMware support with python -m pip install ".[vsphere]".') from None

    server = ask("vCenter hostname or IP")
    if not re.fullmatch(r"[a-zA-Z0-9.\-]+", server):
        raise WizardError("Enter a DNS hostname or IPv4 address without a URL or port.")
    insecure = confirm("Allow an unverified vCenter TLS certificate")
    username = os.environ.get("VSPHERE_USER") or ask("vCenter username")
    password = os.environ.get("VSPHERE_PASSWORD") or secret("vCenter password")
    context = ssl._create_unverified_context() if insecure else ssl.create_default_context()
    connection = None
    try:
        try:
            connection = SmartConnect(
                host=server, user=username, pwd=password, sslContext=context, httpConnectionTimeout=30,
            )
        except vmodl.MethodFault:
            raise
        except Exception:
            raise WizardError("Could not connect to the vCenter API. Check hostname, connectivity and TLS.") from None
        content = connection.RetrieveContent()
        if content.about.apiType != "VirtualCenter":
            raise WizardError("Connect to the vCenter that manages the ESXi hosts.")
        selected = discover(content, vim)
    except vim.fault.InvalidLogin:
        raise WizardError("vCenter rejected the credentials.") from None
    except vim.fault.NoPermission:
        raise WizardError("The account lacks a required vCenter inventory permission.") from None
    except (OSError, vmodl.MethodFault):
        raise WizardError("vCenter discovery failed. Check connectivity, TLS and API access.") from None
    finally:
        if connection is not None:
            with suppress(OSError, vmodl.MethodFault):
                Disconnect(connection)
    return configuration(server, insecure, *selected)
