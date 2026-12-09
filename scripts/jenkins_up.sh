#!/usr/bin/env bash
# Start Jenkins on http://localhost:8081 (this machine only), connected to the kind network and the host's Docker.
# Usage: scripts/jenkins_up.sh GIT_URL_OR_LOCAL_CLONE [BRANCH]
# The admin password is random: docker exec iv-jenkins cat /var/jenkins_home/admin-password
# Anyone who can log in controls the host's Docker (socket mount), so keep the port bound to 127.0.0.1.
set -euo pipefail
cd "$(dirname "$0")/.."
SRC="${1:?usage: jenkins_up.sh GIT_URL_OR_LOCAL_CLONE [BRANCH]}"
BRANCH="${2:-main}"
export MSYS_NO_PATHCONV=1
MOUNT=()
OPTS="-Djenkins.install.runSetupWizard=false"
if [ -d "$SRC" ]; then
  HOSTDIR="$(cd "$SRC" && (pwd -W 2>/dev/null || pwd))"
  MOUNT=(-v "$HOSTDIR:/git:ro")
  OPTS="$OPTS -Dhudson.plugins.git.GitSCM.ALLOW_LOCAL_CHECKOUT=true"
  SRC=file:///git
fi
# built once; after a change in ci/jenkins run: docker build -t iv-jenkins ci/jenkins
docker image inspect iv-jenkins >/dev/null 2>&1 || docker build -t iv-jenkins ci/jenkins
docker create --name iv-jenkins --restart unless-stopped -p 127.0.0.1:8081:8080 --network kind --memory 2g --group-add 0 \
  -e JAVA_OPTS="$OPTS" "${MOUNT[@]}" \
  -v iv_jenkins_home:/var/jenkins_home -v /var/run/docker.sock:/var/run/docker.sock iv-jenkins >/dev/null
# the setup files go straight into the volume, never onto the host's disk
{
  printf 'mkdir -p /h/setup && cd /h/setup && umask 077\n'
  printf 'printf %%s "%s" > admin-password\n' "$(openssl rand -hex 16)"
  printf 'printf %%s "%s" > registry-url\nprintf %%s "%s" > git-url\nprintf %%s "%s" > git-branch\n' \
    "${REGISTRY:-localhost:5001}" "$SRC" "$BRANCH"
  printf 'cat > kubeconfig <<"KUBE"\n%s\nKUBE\n' "$(kind get kubeconfig --internal --name iv)"
  printf 'cp admin-password /h/admin-password && chown -R 1000:1000 /h/setup /h/admin-password\n'
} | docker run --rm -i -u 0 --entrypoint bash -v iv_jenkins_home:/h iv-jenkins -s
docker start iv-jenkins
# the mounted clone belongs to another user, which git refuses by default
docker exec iv-jenkins git config --global --replace-all safe.directory "/git/.git"
echo "Jenkins: http://localhost:8081 (user admin)"
