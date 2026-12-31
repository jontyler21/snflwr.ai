# Give GitHub's Windows machine a Docker that runs Linux containers, for walk.py.
#
# Docker Desktop isn't on that machine and needs a person who accepts its terms. It runs
# Docker in a small Linux inside Windows (WSL 2), and so does this. As there, the chat page
# reaches the server on Windows as host.docker.internal.
#
#     powershell -File scripts/ci/home_walk/windows_docker.ps1
#
# Only for a machine that is thrown away afterwards.

$ErrorActionPreference = "Stop"
$env:WSL_UTF8 = "1"
$name = "snflwr-walk"
$folder = Join-Path $env:RUNNER_TEMP $name
$linux = "https://cloud-images.ubuntu.com/minimal/releases/noble/release/ubuntu-24.04-minimal-cloudimg-amd64-root.tar.xz"
$docker = "https://download.docker.com/linux/static/stable/x86_64/docker-28.5.2.tgz"

function Invoke-Linux {
    param([string]$Command)
    wsl -d $name -u root -- sh -ec $Command
    if ($LASTEXITCODE -ne 0) { throw "In Linux this ended with ${LASTEXITCODE}: $Command" }
}

New-Item -ItemType Directory -Force -Path $folder | Out-Null
curl.exe -fsSL --retry 3 -o "$folder\linux.tar.xz" $linux
if ($LASTEXITCODE -ne 0) { throw "Linux could not be downloaded" }
wsl --import $name "$folder\disk" "$folder\linux.tar.xz" --version 2
if ($LASTEXITCODE -ne 0) { throw "Linux could not be set up" }

# C: has to be /c, which is how docker compose writes Windows paths for a Linux Docker.
Invoke-Linux "printf '[automount]\nroot=/\n' > /etc/wsl.conf"
wsl --terminate $name
Invoke-Linux "curl -fsSL --retry 3 $docker | tar -xz -C /usr/local/bin --strip-components=1"
Invoke-Linux "command -v iptables || (apt-get -qq update && apt-get -qq install -y iptables) > /dev/null"

$windows = (Invoke-Linux "ip -4 route show default").Trim().Split(" ")[2]
$linuxAddress = (Invoke-Linux "hostname -I").Trim().Split(" ")[0]
Write-Host "Linux reaches Windows at $windows, and Windows reaches Linux at $linuxAddress"

# Docker Desktop passes what a container sends to host.docker.internal on from a program on
# Windows, so the firewall has no part in it. Here it comes from the network of the Linux.
New-NetFirewallRule -DisplayName $name -Direction Inbound -Action Allow -RemoteAddress $linuxAddress | Out-Null

# The server listens only on 127.0.0.1. Docker Desktop's own program connects to it there.
Start-Service iphlpsvc
netsh interface portproxy add v4tov4 listenaddress=$windows listenport=39150 connectaddress=127.0.0.1 connectport=39150
if ($LASTEXITCODE -ne 0) { throw "Windows can't pass connections on to the server" }

# Windows makes the process and not this script, because it has to outlive the step of the
# workflow. The Linux ends as soon as nothing from Windows runs in it any more.
$serve = "exec dockerd -H tcp://${linuxAddress}:2375 --host-gateway-ip $windows " +
    "> /var/log/dockerd.log 2>&1"
$made = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
    -Arguments @{ CommandLine = "wsl.exe -d $name -u root -- sh -c `"$serve`"" }
if ($made.ReturnValue -ne 0) { throw "Docker could not be started: $($made.ReturnValue)" }

# Not through 127.0.0.1: what passes connections on there drops what "docker run" and
# "docker exec" still have to say once their input is closed.
$env:DOCKER_HOST = "tcp://${linuxAddress}:2375"
"DOCKER_HOST=$env:DOCKER_HOST", "COMPOSE_CONVERT_WINDOWS_PATHS=1" |
    Out-File -FilePath $env:GITHUB_ENV -Append -Encoding utf8
$ErrorActionPreference = "Continue"
foreach ($second in 1..60) {
    docker info --format "{{.OSType}} {{.ServerVersion}}" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $said = docker run --rm alpine:3 echo "a container speaks"
        Write-Host $said
        exit [int]($said -ne "a container speaks")
    }
    Start-Sleep -Seconds 1
}
wsl -d $name -u root -- tail -n 30 /var/log/dockerd.log
exit 1
