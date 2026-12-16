#!/usr/bin/env python3
"""Finds the tools and services installed on this server (Docker, Jenkins, Ansible, nginx ...).

Read-only and standard library only. It runs inside the dashboard reader, so it has the
permissions of the logged-in user and nothing more.

How a tool is found, in this order of trust:
  * the package manager (dpkg or rpm) says a matching package is installed
  * systemd knows a matching service
  * a matching program exists in a standard folder or in the user's own bin folders
  * a matching process is running

Ports are matched by the tool's usual port numbers while its service is running. A normal user
cannot see which process owns another user's port, so this is a good guess, not proof.
"""
import fnmatch
import glob
import gzip
import json
import os
import re
import shutil
import subprocess
import time

CONTAINERS, CICD, AUTOMATION, WEB, DATABASES = "Containers", "CI/CD", "Automation", "Web servers", "Databases"
MONITORING, MESSAGING, SECURITY, NETWORK = "Monitoring", "Messaging", "Security", "Networking"
LANGUAGES, DEVTOOLS, CLOUD = "Languages", "Dev tools", "Cloud"


def _t(id, name, category, description, bins=(), version=("--version",), units=(), pkgs=(),
       ports=(), procs=(), cmd=(), snaps=(), slow=False):
    """One catalog entry. `version` is the fixed argument list that prints the version, or None."""
    return {"id": id, "name": name, "category": category, "description": description,
            "bins": list(bins), "version": list(version) if version else None, "units": list(units),
            "pkgs": list(pkgs), "ports": list(ports), "procs": list(procs), "cmd": list(cmd),
            "snaps": list(snaps), "slow": slow}


CATALOG = [
    _t("docker", "Docker", CONTAINERS, "Container engine", ["docker"], units=["docker.service", "docker.socket"],
       pkgs=["docker.io", "docker-ce", "docker-engine", "moby-engine"], ports=[2375, 2376], procs=["dockerd"], snaps=["docker"]),
    _t("compose", "Docker Compose", CONTAINERS, "Runs multi-container apps", ["docker-compose"],
       pkgs=["docker-compose", "docker-compose-plugin", "docker-compose-v2"]),
    _t("podman", "Podman", CONTAINERS, "Daemonless container engine", ["podman"], units=["podman.socket"], pkgs=["podman"]),
    _t("containerd", "containerd", CONTAINERS, "Container runtime", ["containerd"], units=["containerd.service"],
       pkgs=["containerd", "containerd.io"], procs=["containerd"]),
    _t("kubectl", "kubectl", CONTAINERS, "Kubernetes command line", ["kubectl"], version=["version", "--client"],
       pkgs=["kubectl"], snaps=["kubectl"]),
    _t("k3s", "K3s", CONTAINERS, "Lightweight Kubernetes", ["k3s"], units=["k3s.service", "k3s-agent.service"],
       ports=[6443], procs=["k3s-server"]),
    _t("microk8s", "MicroK8s", CONTAINERS, "Kubernetes from Canonical", ["microk8s"], version=None,
       units=["snap.microk8s.daemon-kubelite.service"], ports=[16443], snaps=["microk8s"]),
    _t("minikube", "Minikube", CONTAINERS, "Local Kubernetes", ["minikube"], version=["version", "--short"]),
    _t("helm", "Helm", CONTAINERS, "Kubernetes package manager", ["helm"], version=["version", "--short"], snaps=["helm"]),
    _t("kind", "kind", CONTAINERS, "Kubernetes in Docker", ["kind"], version=["version"]),

    _t("jenkins", "Jenkins", CICD, "CI/CD automation server", [], version=None, units=["jenkins.service"],
       pkgs=["jenkins"], ports=[8080], cmd=["jenkins.war"]),
    _t("gitlab-runner", "GitLab Runner", CICD, "Runs GitLab CI jobs", ["gitlab-runner"], units=["gitlab-runner.service"],
       pkgs=["gitlab-runner"]),
    _t("gitlab", "GitLab", CICD, "Git hosting and CI server", [], version=None, units=["gitlab-runsvdir.service"],
       pkgs=["gitlab-ce", "gitlab-ee"], ports=[80, 443]),

    _t("ansible", "Ansible", AUTOMATION, "Configuration management", ["ansible"], pkgs=["ansible", "ansible-core"]),
    _t("terraform", "Terraform", AUTOMATION, "Infrastructure as code", ["terraform"], version=["version"], pkgs=["terraform"]),
    _t("opentofu", "OpenTofu", AUTOMATION, "Open source Terraform fork", ["tofu"], version=["version"], pkgs=["tofu"]),
    _t("packer", "Packer", AUTOMATION, "Builds machine images", ["packer"], version=["version"], pkgs=["packer"]),
    _t("vagrant", "Vagrant", AUTOMATION, "Reproducible dev environments", ["vagrant"], pkgs=["vagrant"]),
    _t("pulumi", "Pulumi", AUTOMATION, "Infrastructure as code in programming languages", ["pulumi"], version=["version"]),
    _t("puppet", "Puppet", AUTOMATION, "Configuration management", ["puppet"], units=["puppet.service", "puppetserver.service"],
       pkgs=["puppet-agent", "puppet", "puppetserver"], ports=[8140]),
    _t("salt", "Salt", AUTOMATION, "Remote execution and configuration", ["salt-minion", "salt-master", "salt"],
       units=["salt-minion.service", "salt-master.service"], pkgs=["salt-minion", "salt-master"], ports=[4505, 4506]),

    _t("nginx", "nginx", WEB, "Web server and reverse proxy", ["nginx"], version=["-v"], units=["nginx.service"],
       pkgs=["nginx", "nginx-full", "nginx-light", "nginx-core"], ports=[80, 443], procs=["nginx"]),
    _t("apache", "Apache HTTP Server", WEB, "Web server", ["apache2", "httpd"], version=["-v"],
       units=["apache2.service", "httpd.service"], pkgs=["apache2", "httpd"], ports=[80, 443], procs=["apache2", "httpd"]),
    _t("caddy", "Caddy", WEB, "Web server with automatic HTTPS", ["caddy"], version=["version"], units=["caddy.service"],
       pkgs=["caddy"], ports=[80, 443, 2019], procs=["caddy"]),
    _t("haproxy", "HAProxy", WEB, "Load balancer", ["haproxy"], version=["-v"], units=["haproxy.service"],
       pkgs=["haproxy"], ports=[80, 443], procs=["haproxy"]),
    _t("traefik", "Traefik", WEB, "Reverse proxy for containers", ["traefik"], version=["version"],
       units=["traefik.service"], ports=[80, 443, 8080], procs=["traefik"]),
    _t("tomcat", "Apache Tomcat", WEB, "Java web application server", [], version=None,
       units=["tomcat.service", "tomcat9.service", "tomcat10.service"], pkgs=["tomcat9", "tomcat10"],
       ports=[8080], cmd=["org.apache.catalina"]),

    _t("mysql", "MySQL / MariaDB", DATABASES, "SQL database", ["mysql", "mariadb", "mysqld", "mariadbd"],
       units=["mysql.service", "mariadb.service", "mysqld.service"],
       pkgs=["mysql-server", "mariadb-server", "mysql-community-server", "mariadb"], ports=[3306], procs=["mysqld", "mariadbd"]),
    _t("postgresql", "PostgreSQL", DATABASES, "SQL database", ["psql", "postgres"], units=["postgresql.service"],
       pkgs=["postgresql", "postgresql-[0-9]*", "postgresql[0-9]*-server"], ports=[5432], procs=["postgres"]),
    _t("mongodb", "MongoDB", DATABASES, "Document database", ["mongod", "mongosh", "mongo"],
       units=["mongod.service", "mongodb.service"], pkgs=["mongodb-org", "mongodb-server", "mongodb"], ports=[27017], procs=["mongod"]),
    _t("redis", "Redis", DATABASES, "In-memory data store", ["redis-server", "redis-cli"],
       units=["redis-server.service", "redis.service"], pkgs=["redis-server", "redis"], ports=[6379], procs=["redis-server"]),
    _t("memcached", "Memcached", DATABASES, "In-memory cache", ["memcached"], units=["memcached.service"],
       pkgs=["memcached"], ports=[11211], procs=["memcached"]),
    _t("elasticsearch", "Elasticsearch", DATABASES, "Search and analytics engine", [], version=None,
       units=["elasticsearch.service"], pkgs=["elasticsearch"], ports=[9200, 9300], cmd=["org.elasticsearch"]),
    _t("influxdb", "InfluxDB", DATABASES, "Time series database", ["influxd"], units=["influxdb.service"],
       pkgs=["influxdb", "influxdb2"], ports=[8086], procs=["influxd"]),
    _t("sqlite", "SQLite", DATABASES, "File-based SQL database", ["sqlite3"], pkgs=["sqlite3"]),

    _t("prometheus", "Prometheus", MONITORING, "Metrics and alerting", ["prometheus"], units=["prometheus.service"],
       pkgs=["prometheus"], ports=[9090], procs=["prometheus"]),
    _t("grafana", "Grafana", MONITORING, "Dashboards", ["grafana-server", "grafana"], version=None,
       units=["grafana-server.service"], pkgs=["grafana", "grafana-enterprise"], ports=[3000], procs=["grafana", "grafana-server"]),
    _t("node-exporter", "Node Exporter", MONITORING, "Machine metrics for Prometheus", ["node_exporter", "prometheus-node-exporter"],
       units=["node_exporter.service", "prometheus-node-exporter.service"], pkgs=["prometheus-node-exporter"], ports=[9100]),
    _t("alertmanager", "Alertmanager", MONITORING, "Routes Prometheus alerts", ["alertmanager"],
       units=["alertmanager.service", "prometheus-alertmanager.service"], pkgs=["prometheus-alertmanager"], ports=[9093]),
    _t("loki", "Loki", MONITORING, "Log storage", ["loki"], units=["loki.service"], ports=[3100]),
    _t("telegraf", "Telegraf", MONITORING, "Metrics collector", ["telegraf"], units=["telegraf.service"], pkgs=["telegraf"]),
    _t("zabbix", "Zabbix", MONITORING, "Monitoring server and agent", ["zabbix_agent2", "zabbix_agentd"],
       units=["zabbix-agent.service", "zabbix-agent2.service", "zabbix-server.service"],
       pkgs=["zabbix-agent", "zabbix-agent2", "zabbix-server-mysql", "zabbix-server-pgsql"], ports=[10050, 10051]),
    _t("netdata", "Netdata", MONITORING, "Real-time monitoring", ["netdata"], units=["netdata.service"], pkgs=["netdata"], ports=[19999]),
    _t("cockpit", "Cockpit", MONITORING, "Web console for Linux servers", [], version=None,
       units=["cockpit.socket", "cockpit.service"], pkgs=["cockpit"], ports=[9090]),

    _t("rabbitmq", "RabbitMQ", MESSAGING, "Message broker", ["rabbitmqctl"], version=None, units=["rabbitmq-server.service"],
       pkgs=["rabbitmq-server"], ports=[5672, 15672, 25672]),
    _t("kafka", "Apache Kafka", MESSAGING, "Event streaming", [], version=None, units=["kafka.service"], ports=[9092], cmd=["kafka.Kafka"]),
    _t("mosquitto", "Mosquitto", MESSAGING, "MQTT broker", ["mosquitto"], version=["-h"], units=["mosquitto.service"],
       pkgs=["mosquitto"], ports=[1883, 8883], procs=["mosquitto"]),

    _t("fail2ban", "Fail2ban", SECURITY, "Blocks repeated failed logins", ["fail2ban-client"], units=["fail2ban.service"], pkgs=["fail2ban"]),
    _t("ufw", "UFW", SECURITY, "Simple firewall", ["ufw"], units=["ufw.service"], pkgs=["ufw"]),
    _t("firewalld", "firewalld", SECURITY, "Dynamic firewall", ["firewall-cmd"], units=["firewalld.service"], pkgs=["firewalld"]),
    _t("auditd", "Linux Audit", SECURITY, "Records security events", ["auditctl"], version=["-v"], units=["auditd.service"], pkgs=["auditd"]),
    _t("wazuh", "Wazuh", SECURITY, "Security monitoring", [], version=None, units=["wazuh-agent.service", "wazuh-manager.service"],
       pkgs=["wazuh-agent", "wazuh-manager"], ports=[1514, 1515, 55000]),
    _t("suricata", "Suricata", SECURITY, "Network intrusion detection", ["suricata"], version=["-V"], units=["suricata.service"], pkgs=["suricata"]),
    _t("crowdsec", "CrowdSec", SECURITY, "Collaborative intrusion prevention", ["cscli"], version=None, units=["crowdsec.service"], pkgs=["crowdsec"]),
    _t("clamav", "ClamAV", SECURITY, "Antivirus", ["clamscan"], units=["clamav-daemon.service", "clamav-freshclam.service"],
       pkgs=["clamav", "clamav-daemon"]),
    _t("trivy", "Trivy", SECURITY, "Vulnerability scanner", ["trivy"], pkgs=["trivy"]),
    _t("lynis", "Lynis", SECURITY, "Security audit tool", ["lynis"], pkgs=["lynis"]),
    _t("nmap", "Nmap", SECURITY, "Network scanner", ["nmap"], pkgs=["nmap"]),
    _t("tshark", "Wireshark (tshark)", SECURITY, "Packet analyser", ["tshark"], pkgs=["tshark"]),

    _t("openvpn", "OpenVPN", NETWORK, "VPN", ["openvpn"], units=["openvpn.service"], pkgs=["openvpn"], ports=[1194]),
    _t("wireguard", "WireGuard", NETWORK, "VPN", ["wg"], pkgs=["wireguard", "wireguard-tools"]),
    _t("tailscale", "Tailscale", NETWORK, "Private network", ["tailscale"], version=["version"], units=["tailscaled.service"], pkgs=["tailscale"]),

    _t("python", "Python", LANGUAGES, "Python 3", ["python3"], pkgs=["python3"]),
    _t("node", "Node.js", LANGUAGES, "JavaScript runtime", ["node"], pkgs=["nodejs"]),
    _t("java", "Java", LANGUAGES, "Java runtime", ["java"], version=["-version"],
       pkgs=["openjdk-*-jre-headless", "openjdk-*-jdk-headless", "default-jre-headless", "java-*-openjdk-headless"]),
    _t("go", "Go", LANGUAGES, "Go toolchain", ["go"], version=["version"], pkgs=["golang-go"]),
    _t("ruby", "Ruby", LANGUAGES, "Ruby", ["ruby"], pkgs=["ruby"]),
    _t("php", "PHP", LANGUAGES, "PHP", ["php"], pkgs=["php-cli"]),
    _t("dotnet", ".NET", LANGUAGES, ".NET SDK or runtime", ["dotnet"]),
    _t("rust", "Rust", LANGUAGES, "Rust compiler", ["rustc"], pkgs=["rustc"]),
    _t("gcc", "GCC", LANGUAGES, "C compiler", ["gcc"], pkgs=["gcc"]),

    _t("git", "Git", DEVTOOLS, "Version control", ["git"], pkgs=["git"]),
    _t("gh", "GitHub CLI", DEVTOOLS, "GitHub on the command line", ["gh"], pkgs=["gh"]),
    _t("make", "Make", DEVTOOLS, "Build automation", ["make"], pkgs=["make"]),

    _t("aws", "AWS CLI", CLOUD, "Amazon Web Services command line", ["aws"], pkgs=["awscli"], snaps=["aws-cli"], slow=True),
    _t("az", "Azure CLI", CLOUD, "Microsoft Azure command line", ["az"], pkgs=["azure-cli"], slow=True),
    _t("gcloud", "Google Cloud CLI", CLOUD, "Google Cloud command line", ["gcloud"], pkgs=["google-cloud-cli"], snaps=["google-cloud-sdk"], slow=True),
]

ORDER = {"running": 0, "failed": 1, "stopped": 2, "installed": 3}
EXTRA_DIRS = ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin",
              "/snap/bin", "~/.local/bin", "~/go/bin", "~/.cargo/bin")
SHOW_PROPERTIES = "Id,LoadState,ActiveState,SubState,UnitFileState,MainPID,ActiveEnterTimestamp,MemoryCurrent,NRestarts"
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
VERSION = re.compile(r"(\d+(?:\.\d+)+)")
PACKAGE = re.compile(r"([^\s,()]+)\s+\(([^)]*)\)")
BASE_SNAP = re.compile(r"^(core\d*|bare|snapd|gnome-.*|gtk-.*|mesa-.*|kf5-.*)$")
_VERSION_CACHE = {}  # program path -> (modified time, size, version)


def clean(text, limit=200):
    """Printable text only. Names and command lines come from files other people can influence."""
    return CONTROL.sub(" ", str(text))[:limit].strip()


def extract_version(text):
    """The first dotted number in the first few lines, or None."""
    for line in str(text).splitlines()[:6]:
        found = VERSION.search(line)
        if found:
            return found.group(1)
    return None


def search_path(environ, extra_dirs=EXTRA_DIRS):
    """PATH plus the usual folders. Relative entries (such as the current folder) are dropped."""
    home = environ.get("HOME") or os.path.expanduser("~")
    parts = environ.get("PATH", "").split(":")
    parts += [home + d[1:] if d.startswith("~") else d for d in extra_dirs]
    found = []
    for part in parts:
        if part.startswith("/") and part not in found:
            found.append(part)
    return ":".join(found)


def tool_env(path, environ):
    """A small, fixed environment for the programs we run."""
    env = {"PATH": path, "HOME": environ.get("HOME", "/"), "LC_ALL": "C", "LANG": "C", "NO_COLOR": "1",
           "TERM": "dumb", "CHECKPOINT_DISABLE": "1", "DOCKER_CLI_HINTS": "false"}
    for name in ("XDG_RUNTIME_DIR", "DOCKER_HOST"):
        if environ.get(name):
            env[name] = environ[name]
    return env


def run_full(argv, env, timeout=5):
    """(exit code, stdout, stderr). The code is None if the program could not be run."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env,
                              stdin=subprocess.DEVNULL, errors="replace")
    except subprocess.TimeoutExpired:
        return None, "", "timed out"
    except (OSError, ValueError) as error:
        return None, "", str(error)
    return done.returncode, done.stdout, done.stderr


# ---- parsers (pure functions, tested without a real server)

def parse_show(text):
    """Blocks of Key=Value lines separated by blank lines, as printed by `systemctl show`."""
    units, current = [], {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                units.append(current)
                current = {}
            continue
        key, sep, value = line.partition("=")
        if sep:
            current[key] = value
    if current:
        units.append(current)
    return units


def parse_dpkg(text):
    """name <TAB> version <TAB> status, for packages that are fully installed."""
    found = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[2].startswith("ii"):
            found[parts[0].split(":")[0]] = parts[1]
    return found


def parse_rpm(text):
    found = {}
    for line in text.splitlines():
        name, _, version = line.partition("\t")
        if name and version:
            found[name] = version
    return found


def parse_snap(text):
    """Rows of `snap list`, without the base snaps that every system has."""
    rows = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 5:
            continue
        name, version, _, tracking, publisher = parts[:5]
        notes = " ".join(parts[5:])
        if BASE_SNAP.match(name) or "base" in notes or "snapd" in notes:
            continue
        rows.append({"name": clean(name, 60), "version": clean(version, 40),
                     "channel": clean(tracking, 40), "publisher": clean(publisher, 40)})
    return rows


def parse_apt_history(text):
    """Events from /var/log/apt/history.log: who ran what, and which packages they asked for."""
    events = []
    for block in re.split(r"\n\s*\n", text.strip()):
        entry = {"date": "", "command": "", "by": "root", "install": [], "remove": []}
        for line in block.splitlines():
            key, _, value = line.partition(": ")
            if key == "Start-Date":
                entry["date"] = clean(re.sub(r"\s+", " ", value), 30)
            elif key == "Commandline":
                entry["command"] = clean(value, 160)
            elif key == "Requested-By":
                entry["by"] = clean(value.split(" (")[0], 32) or "root"
            elif key == "Install":
                entry["install"] += [(n.split(":")[0], "automatic" in info) for n, info in PACKAGE.findall(value)]
            elif key in ("Remove", "Purge"):
                entry["remove"] += [n.split(":")[0] for n, _ in PACKAGE.findall(value)]
        if entry["date"]:
            events.append(entry)
    return events


def user_installed(events, installed, limit=80):
    """Packages someone asked for by name and that are still installed, newest first.
    Packages pulled in only as dependencies are left out."""
    asked = {}
    for event in events:  # oldest first
        for name, automatic in event["install"]:
            if not automatic:
                asked[name] = event
        for name in event["remove"]:
            asked.pop(name, None)
    rows = [{"name": name, "version": clean(installed[name], 60), "source": "apt", "date": event["date"],
             "by": event["by"], "command": event["command"]}
            for name, event in asked.items() if name in installed]
    rows.sort(key=lambda r: (r["date"], r["name"]), reverse=True)
    return rows[:limit]


def parse_docker(text):
    """Containers from `docker ps -a --format '{{json .}}'`."""
    rows = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            rows.append({"name": clean(item.get("Names", ""), 80), "image": clean(item.get("Image", ""), 120),
                         "state": clean(item.get("State", ""), 20), "status": clean(item.get("Status", ""), 60),
                         "ports": clean(item.get("Ports", ""), 160)})
    return rows[:100]


def match_package(patterns, installed):
    """The first installed package that fits one of the names (names may use * and ?)."""
    for pattern in patterns:
        if any(ch in pattern for ch in "*?["):
            for name in sorted(installed):
                if fnmatch.fnmatchcase(name, pattern):
                    return name, installed[name]
        elif pattern in installed:
            return pattern, installed[pattern]
    return None


def package_version(raw):
    """'5:26.1.0-1~ubuntu.24.04' -> '26.1.0'"""
    return extract_version(raw) or clean(raw, 30)


def memory_mb(value):
    """MemoryCurrent in megabytes, or None when systemd does not account for it."""
    if value and value.isdigit() and int(value) < 2 ** 62:
        return round(int(value) / 1048576, 1)
    return None


def unit_info(name, props):
    pid = props.get("MainPID", "0")
    active = props.get("ActiveState", "")
    return {"name": name, "active": active, "sub": props.get("SubState", ""),
            "enabled": props.get("UnitFileState", ""),
            "pid": int(pid) if pid.isdigit() and int(pid) > 0 else None,
            "since": clean(props.get("ActiveEnterTimestamp", ""), 40) if active == "active" else "",
            "memory_mb": memory_mb(props.get("MemoryCurrent", "")),
            "restarts": int(props["NRestarts"]) if props.get("NRestarts", "").isdigit() else None}


def build_tool(entry, units, packages, snaps, binary, binary_version, names, java, listening):
    """Combine everything known about one catalog entry. Returns None if it is not installed.

    units: unit name -> systemd properties     packages: name -> version
    snaps: snap name -> version                binary: (name, path) or None
    names: process name -> pids                java: command lines of Java processes
    listening: port -> {"protocols": [...], "scope": "network" | "this server only"}"""
    evidence = []
    loaded = [(u, units[u]) for u in entry["units"] if units.get(u, {}).get("LoadState") == "loaded"]
    package = match_package(entry["pkgs"], packages)
    snap = next(((s, snaps[s]) for s in entry["snaps"] if s in snaps), None)
    process = next((n for n in entry["procs"] if n in names), None)
    needle = next((c for c in entry["cmd"] if any(c in line for line in java)), None)

    if package:
        evidence.append(f"package {package[0]} {clean(package[1], 40)}")
    if snap:
        evidence.append(f"snap {snap[0]} {snap[1]}")
    if binary:
        evidence.append(f"program {binary[1]}")
    for name, props in loaded:
        evidence.append(f"service {name} ({props.get('ActiveState', '?')})")
    if process:
        evidence.append(f"process {process} (pid {names[process][0]})")
    elif needle:
        evidence.append(f"Java process running {needle}")
    if not evidence:
        return None

    active = [(u, p) for u, p in loaded if p.get("ActiveState") in ("active", "activating", "reloading")]
    failed = [(u, p) for u, p in loaded if p.get("ActiveState") == "failed"]
    if active or process or needle:
        status = "running"
    elif failed:
        status = "failed"
    elif loaded:
        status = "stopped"
    else:
        status = "installed"
    shown = active or failed or loaded

    version = package_version(package[1]) if package else (clean(snap[1], 30) if snap else binary_version)
    ports = []
    if status == "running":
        for number in entry["ports"]:
            if number in listening:
                ports.append({"port": number, "protocol": "/".join(listening[number]["protocols"]).upper(),
                              "scope": listening[number]["scope"]})
    return {"id": entry["id"], "name": entry["name"], "category": entry["category"],
            "description": entry["description"], "status": status, "version": version,
            "package": {"name": package[0], "version": clean(package[1], 60)} if package else None,
            "snap": snap[0] if snap else None, "path": binary[1] if binary else None,
            "enabled": shown[0][1].get("UnitFileState", "") if shown else "",
            "units": [unit_info(u, p) for u, p in shown], "ports": ports, "evidence": evidence,
            "managed": bool(active), "containers": None, "note": ""}


def refine(tool, etc="/etc"):
    """Corrections that need more than the service state."""
    if tool["id"] != "ufw" or tool["status"] != "running":
        return tool
    try:
        with open(os.path.join(etc, "ufw", "ufw.conf")) as handle:
            conf = handle.read(20000)
    except OSError:
        tool["note"] = "TuxDeck cannot read whether the firewall is switched on. Run: sudo ufw status"
        return tool
    if re.search(r"^\s*ENABLED\s*=\s*no\b", conf, re.I | re.M):
        tool["status"] = "stopped"
        tool["note"] = "The ufw service is loaded, but the firewall is switched off (ENABLED=no in /etc/ufw/ufw.conf)."
    return tool


# ---- reading the real server

def read_history(directory="/var/log/apt", limit=3_000_000):
    """The current and rotated apt history logs as one text, oldest first."""
    old = []
    for path in glob.glob(os.path.join(directory, "history.log.*.gz")):
        found = re.search(r"\.(\d+)\.gz$", path)
        if found:
            old.append((int(found.group(1)), path))
    files = [path for _, path in sorted(old, reverse=True)] + [os.path.join(directory, "history.log")]
    text = ""
    for path in files:
        try:
            opener = gzip.open if path.endswith(".gz") else open
            with opener(path, "rt", errors="replace") as handle:
                text += handle.read(limit) + "\n\n"
        except (OSError, EOFError, ValueError):
            continue
    return text


def running_processes(root="/proc"):
    """(process name -> pids, command lines of Java and .NET processes)."""
    names, managed = {}, []
    try:
        entries = os.listdir(root)
    except OSError:
        return names, managed
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"{root}/{entry}/comm") as handle:
                comm = handle.read().strip()
        except OSError:
            continue
        names.setdefault(comm, []).append(int(entry))
        if comm in ("java", "dotnet"):
            try:
                with open(f"{root}/{entry}/cmdline", "rb") as handle:
                    managed.append(handle.read(4096).replace(b"\0", b" ").decode(errors="replace"))
            except OSError:
                pass
    return names, managed


def listening_ports(ports):
    """port -> protocols and reach, from the rows the dashboard reader already builds."""
    found = {}
    for row in ports or []:
        item = found.setdefault(row["port"], {"protocols": [], "scope": "this server only"})
        if row["protocol"] not in item["protocols"]:
            item["protocols"].append(row["protocol"])
        if row["scope"] == "network":
            item["scope"] = "network"
    return found


def program_version(entry, path, env, deadline):
    """Ask a program for its version. Results are kept until the program file changes."""
    if not entry["version"]:
        return None
    try:
        info = os.stat(path)
    except OSError:
        return None
    key = (info.st_mtime_ns, info.st_size)
    cached = _VERSION_CACHE.get(path)
    if cached and cached[0] == key:
        return cached[1]
    if time.monotonic() > deadline:  # keep one scan short; the rest is filled in next time
        return None
    code, out, err = run_full([path] + entry["version"], env, timeout=10 if entry["slow"] else 4)
    version = extract_version(out + "\n" + err) if code is not None else None
    if code is not None:
        _VERSION_CACHE[path] = (key, version)
    return version


def docker_details(path, env):
    """(containers or None, note). Asks the Docker engine, which only some accounts may do."""
    code, out, err = run_full([path, "ps", "-a", "--format", "{{json .}}"], env, timeout=8)
    if code == 0:
        return parse_docker(out), ""
    text = err.lower()
    if "permission denied" in text:
        return None, ("This account is not allowed to talk to Docker, so containers are not listed. "
                      "Members of the docker group can; that group is as powerful as root, so TuxDeck does not add anyone to it.")
    if "cannot connect" in text or "is the docker daemon running" in text:
        return None, "Docker is installed but its engine is not running."
    return None, "Docker did not answer."


def read_packages(path, env):
    """(package name -> version, manager name)."""
    if shutil.which("dpkg-query", path=path):
        code, out, _ = run_full(["dpkg-query", "-W", "-f=${Package}\t${Version}\t${db:Status-Abbrev}\n"], env, timeout=20)
        return (parse_dpkg(out), "apt") if code == 0 else ({}, "apt")
    if shutil.which("rpm", path=path):
        code, out, _ = run_full(["rpm", "-qa", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\n"], env, timeout=30)
        return (parse_rpm(out), "rpm") if code == 0 else ({}, "rpm")
    return {}, ""


def scan(ports=None, environ=None, extra_dirs=EXTRA_DIRS, history_dir="/var/log/apt", proc_root="/proc", budget=20):
    """Look at the whole server once and return what was found."""
    environ = dict(os.environ if environ is None else environ)
    path = search_path(environ, extra_dirs)
    env = tool_env(path, environ)
    deadline = time.monotonic() + budget
    notes = []

    packages, manager = read_packages(path, env)
    if not manager:
        notes.append("No package manager (apt or rpm) was found, so tools are found by their services and programs only.")

    units = {}
    systemctl = shutil.which("systemctl", path=path)
    if systemctl:
        names = sorted({u for entry in CATALOG for u in entry["units"]})
        code, out, _ = run_full([systemctl, "show", "--no-pager", "-p", SHOW_PROPERTIES] + names, env, timeout=15)
        units = {block["Id"]: block for block in parse_show(out) if "Id" in block}
    else:
        notes.append("systemd was not found, so service status is not available.")

    snap_rows, snap_versions = [], {}
    if shutil.which("snap", path=path):
        code, out, _ = run_full(["snap", "list"], env, timeout=10)
        snap_rows = parse_snap(out) if code == 0 else []
        if code == 0:  # every snap, including base ones, for version lookups
            snap_versions = {line.split()[0]: line.split()[1] for line in out.splitlines()[1:] if len(line.split()) >= 2}

    process_names, java = running_processes(proc_root)
    listening = listening_ports(ports)
    tools = []
    for entry in CATALOG:
        binary, version = None, None
        for name in entry["bins"]:
            found = shutil.which(name, path=path)
            if found:
                binary = (name, found)
                break
        if binary and not match_package(entry["pkgs"], packages):
            version = program_version(entry, binary[1], env, deadline)
        tool = build_tool(entry, units, packages, snap_versions, binary, version, process_names, java, listening)
        if not tool:
            continue
        tool = refine(tool)
        if entry["id"] == "docker" and binary:
            tool["containers"], tool["note"] = docker_details(binary[1], env)
        tools.append(tool)
    tools.sort(key=lambda t: (ORDER[t["status"]], t["category"], t["name"].lower()))

    added = []
    if manager == "apt":
        added += user_installed(parse_apt_history(read_history(history_dir)), packages)
    else:
        notes.append("The list of software added by people needs the apt history, which this system does not have.")
    added += [{"name": row["name"], "version": row["version"], "source": "snap", "date": "",
               "by": row["publisher"], "command": f"snap channel {row['channel']}"} for row in snap_rows[:40]]
    return {"scanned_at": int(time.time()), "tools": tools, "added": added, "notes": notes,
            "packages": len(packages), "manager": manager}
