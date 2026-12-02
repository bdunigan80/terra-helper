import json
import os
import socket
import ssl
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from .common import WizardError, ask, choose, choose_inventory, literal, provider, secret, settings


TLS_MODES = {
    "Default verification": "Use Python's trusted certificates. Choose this for public certificates or if SSL_CERT_FILE is already configured.",
    "Operating system trust": "Use certificates already trusted by your computer. Choose this if your browser trusts the proxy but Python does not. Requires the optional truststore package.",
    "Root CA file": "Use a public PEM certificate from your private CA. Choose this when you have the file and want to keep verification enabled.",
    "Skip verification": "Use only for a trusted lab. Discovery and the generated Terraform still use HTTPS but cannot verify the server's identity.",
}


def choose_tls_context():
    mode = choose("Proxmox TLS verification", TLS_MODES, help_text="\n".join(
        f"{name} — {description}" for name, description in TLS_MODES.items()
    ))
    if mode == "Skip verification":
        return ssl._create_unverified_context(), True
    if mode == "Operating system trust":
        try:
            import truststore
        except ImportError:
            raise WizardError(
                'Operating system trust requires the truststore package. Install Terra Helper with the "system-trust" extra and relaunch.'
            ) from None
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), False
    context = ssl.create_default_context()
    if mode == "Root CA file":
        path = Path(ask("Path to the public root CA PEM on this computer")).expanduser()
        try:
            context.load_verify_locations(cafile=path)
        except OSError as exc:
            raise WizardError(f"Could not load the root CA PEM from {path}. Check that the file exists and contains a PEM certificate.") from exc
    return context, False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def connection_problem(reason):
    if isinstance(reason, socket.gaierror):
        return "DNS could not resolve the hostname. Check the name or use the node's management IP."
    if isinstance(reason, ssl.SSLCertVerificationError):
        if reason.verify_code in (19, 20, 21):
            return "Python could not verify the certificate issuer. If your proxy uses a private CA, launch Terra Helper with SSL_CERT_FILE set to the trusted root CA PEM."
        return "TLS certificate verification failed. Check the hostname and certificate trust."
    if isinstance(reason, ssl.SSLError):
        return "The TLS handshake failed. Check that the endpoint serves HTTPS."
    if isinstance(reason, TimeoutError):
        return "The request timed out. Check VPN access and whether the HTTPS port in the URL is reachable."
    if isinstance(reason, ConnectionRefusedError):
        return "The connection was refused. Check the Proxmox web service and HTTPS port."
    return "Could not reach the API. Check the network route, firewall, and HTTPS port."


def configuration(endpoint, insecure, node, storage, bridge, template_id, source_node=None):
    clone_settings = settings(vm_id=template_id, datastore_id=storage, full=True,
                              **({"node_name": source_node} if source_node and source_node != node else {}))
    return provider("proxmox", "bpg/proxmox", "~> 0.109.0",
                    settings(endpoint=endpoint, insecure=insecure)) + f'''variable "vm_name" {{
  type        = string
  description = "Name of the VM to clone"
}}

resource "proxmox_virtual_environment_vm" "vm" {{
  name      = var.vm_name
  node_name = {literal(node)}

  clone {{
{indent(clone_settings)}
  }}

  network_device {{
{indent(settings(bridge=bridge))}
  }}
}}
'''


def indent(lines):
    return "\n".join("  " + line for line in lines.splitlines())


def storage_visibility(get):
    try:
        permissions = get("/access/permissions", expected=dict)
    except WizardError:
        return "Proxmox did not return the token's effective permissions."
    storage_privileges = {"Datastore.Audit", "Datastore.AllocateSpace"}
    for path, privileges in permissions.items():
        if path.startswith("/storage/") and storage_privileges.intersection(privileges):
            return "The token has storage privileges on at least one storage path. Check the ACL for the intended storage ID."
        if path in ("/", "/storage") and any(privileges.get(privilege) for privilege in storage_privileges):
            return "The token reports inherited storage privileges. Check that the intended storage exists on the selected node."
    return "The token reports no effective storage privileges. Check the API token ACL in Datacenter → Permissions."


def discover(get):
    online_nodes = {row["node"] for row in get("/nodes") if row["status"] == "online"}
    node = choose("Destination Proxmox node", online_nodes)
    path = "/nodes/" + quote(node, safe="")
    storage_path = path + "/storage"
    # Let Proxmox apply node restrictions, enabled status, and VM disk content rules.
    eligible = get(storage_path + "?content=images&enabled=1")
    active = [row for row in eligible if row.get("active")]
    if not active:
        if eligible:
            names = ", ".join(sorted(row["storage"] for row in eligible))
            raise WizardError(f"VM disk storage on Proxmox node {node} is inactive: {names}. "
                              "Check its status in Proxmox or choose another node.")
        visible = get(storage_path)
        if visible:
            names = ", ".join(sorted(row["storage"] for row in visible))
            raise WizardError(f"No enabled storage for Disk image content is available to this token on node {node}. "
                              f"Visible storage: {names}. Check Datacenter → Storage for content and node restrictions.")
        raise WizardError(f"The Proxmox VE API returned an empty storage list for node {node}. "
                          f"{storage_visibility(get)} Storage discovery requires Datastore.Audit or "
                          "Datastore.AllocateSpace on /storage/<storage-id>.")
    bridges = [
        row for row in get(path + "/network")
        if row.get("active") and row.get("type") in ("bridge", "OVSBridge")
    ]
    templates = [
        row for row in get("/cluster/resources?type=vm")
        if row.get("type") == "qemu" and row.get("template") and row.get("node") in online_nodes
    ]
    storage, bridge, template = choose_inventory(f"Deployment inventory for {node}", [
        ("VM disk storage", active, storage_label),
        ("Network bridge", bridges, lambda row: f"{row['iface']} ({row['type']})"),
        ("QEMU VM template", templates, lambda row: f"{row.get('name', 'Unnamed')} ({row['vmid']}) on {row['node']}"),
    ])
    return node, storage["storage"], bridge["iface"], int(template["vmid"]), template["node"]


def storage_label(row):
    details = [row["type"]] if row.get("type") else []
    if "shared" in row:
        details.append("shared" if row["shared"] else "local")
    if "avail" in row:
        details.append(f"{row['avail'] / (1024 ** 3):,.1f} GiB free")
    return f"{row['storage']} ({', '.join(details)})" if details else row["storage"]


def run():
    endpoint = ask(
        "Proxmox HTTPS endpoint (use the browser URL, such as https://pve.example.com for a proxy "
        "or https://192.0.2.10:8006 for a direct node)"
    ).rstrip("/")
    url = urlsplit(endpoint)
    if url.scheme != "https" or not url.hostname or any((
        url.username, url.password, url.path, url.query, url.fragment, "@" in url.netloc,
    )):
        raise WizardError("Enter an HTTPS endpoint with only a hostname and optional port.")
    if url.port == 0:
        raise WizardError("Enter a valid HTTPS port.")
    context, insecure = choose_tls_context()
    token = os.environ.get("PROXMOX_VE_API_TOKEN") or secret(
        "Proxmox API token (user@realm!token=secret)", visible_in_gui=True,
    )
    if "=" not in token or "\r" in token or "\n" in token:
        raise WizardError("Enter an API token in user@realm!token=secret format.")
    opener = build_opener(NoRedirect(), HTTPSHandler(context=context))

    def get(path, *, expected=list):
        target = endpoint + "/api2/json" + path
        request = Request(target, headers={"Authorization": "PVEAPIToken=" + token})
        try:
            with opener.open(request, timeout=30) as response:
                payload = json.load(response)
        except HTTPError as exc:
            hints = {
                401: "Check the token ID, realm, secret, and expiration.",
                403: "Check the API token's permissions for this inventory.",
                404: "Check that the endpoint is a Proxmox VE API endpoint.",
            }
            hint = hints.get(exc.code, "Check the Proxmox web service or reverse proxy.")
            raise WizardError(f"Proxmox API GET {target} returned HTTP {exc.code}. {hint}") from None
        except URLError as exc:
            raise WizardError(f"Proxmox API GET {target} failed. {connection_problem(exc.reason)}") from None
        except OSError as exc:
            raise WizardError(f"Proxmox API GET {target} failed. {connection_problem(exc)}") from None
        except ValueError:
            raise WizardError(f"Proxmox API GET {target} returned invalid JSON. Check whether a proxy served a different page.") from None
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), expected):
            raise WizardError(f"Proxmox API GET {target} returned an unexpected inventory response.")
        return payload["data"]

    return configuration(endpoint, insecure, *discover(get))
