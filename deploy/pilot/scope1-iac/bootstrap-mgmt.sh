#!/usr/bin/env bash
# Запуск строго на машине управления mgmt-01 (192.168.92.10, Ubuntu 26.04.1 LTS)
# Устанавливает полный набор инструментов администратора кластера:
#   terraform, ansible, kubectl (v1.36), helm, git, ssh-key
set -euo pipefail

echo "=== [1/5] Базовые пакеты и Git ==="
sudo apt-get update
sudo apt-get install -y curl gnupg software-properties-common ca-certificates git jq unzip apt-transport-https

echo "=== [2/5] Генерация SSH-ключа opsadmin (если ещё нет) ==="
if [[ ! -f "${HOME}/.ssh/id_ed25519" ]]; then
  mkdir -p "${HOME}/.ssh" && chmod 700 "${HOME}/.ssh"
  ssh-keygen -t ed25519 -C "opsadmin@mgmt-01" -f "${HOME}/.ssh/id_ed25519" -N ""
fi

echo "=== [3/5] Установка Terraform ==="
curl -fsSL https://apt.releases.hashicorp.com/gpg | sudo gpg --dearmor --yes -o /usr/share/keyrings/hashicorp-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(lsb_release -cs) main" \
  | sudo tee /etc/apt/sources.list.d/hashicorp.list
sudo apt-get update && sudo apt-get install -y terraform

echo "=== [4/5] Установка Ansible ==="
sudo apt-get install -y ansible

echo "=== [5/5] Установка kubectl (v1.36) и Helm ==="
sudo mkdir -p -m 755 /etc/apt/keyrings
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.36/deb/Release.key | sudo gpg --dearmor --yes -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
echo 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.36/deb/ /' \
  | sudo tee /etc/apt/sources.list.d/kubernetes.list
sudo apt-get update && sudo apt-get install -y kubectl
curl -4 -fsSL https://packages.buildkite.com/helm-linux/helm-debian/gpgkey | sudo gpg --dearmor --yes -o /etc/apt/keyrings/helm.gpg
echo "deb [signed-by=/etc/apt/keyrings/helm.gpg] https://packages.buildkite.com/helm-linux/helm-debian/any/ any main" \
  | sudo tee /etc/apt/sources.list.d/helm-stable-debian.list
sudo apt-get update && sudo apt-get install -y helm

echo ""
echo "=== Готово! Проверь версии: ==="
terraform -version | head -n 1
ansible --version | head -n 1
kubectl version --client
helm version --short
echo ""
echo "Публичный SSH-ключ для копирования на ноды (ssh-copy-id):"
cat "${HOME}/.ssh/id_ed25519.pub"

