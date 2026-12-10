# Jenkins LTS with the docker CLI (+ BuildKit) and kubectl. Start it with scripts/jenkins_up.sh.
# Credentials (never in the repo): kubeconfig-test (secret file), registry (username/password), registry-url (text);
# setup.groovy creates them on first start from files that jenkins_up.sh copies in.
FROM jenkins/jenkins:2.580.3-lts-jdk21
USER root
RUN apt-get update && apt-get install -y --no-install-recommends docker-cli docker-buildx curl openssl python3 \
 && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 8 --retry-all-errors -C - -o /usr/local/bin/kubectl https://dl.k8s.io/release/v1.33.1/bin/linux/amd64/kubectl \
 && chmod +x /usr/local/bin/kubectl
USER jenkins
RUN jenkins-plugin-cli --plugins git workflow-aggregator pipeline-stage-view credentials-binding plain-credentials timestamper
COPY setup.groovy /usr/share/jenkins/ref/init.groovy.d/setup.groovy
ENV JAVA_OPTS="-Djenkins.install.runSetupWizard=false"
