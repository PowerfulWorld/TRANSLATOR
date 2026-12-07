# Полное руководство по развёртыванию корпоративного кластера Kubernetes через `kubeadm` (под задачу `localtr` + 2×RTX PRO 6000 Blackwell)

Составлено строго по официальной документации Kubernetes ([*Installing kubeadm*](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/install-kubeadm/), [*Container Runtimes*](https://kubernetes.io/docs/setup/production-environment/container-runtimes/), [*Creating a cluster with kubeadm*](https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/create-cluster-kubeadm/)) и адаптировано под нашу гибридную архитектуру:

- **VMware vSphere:** Control Plane (`k8s-cp-01` — 1 ВМ на старт или 3 ВМ для HA etcd) + Infra/Data Worker (`k8s-infra-01`: `Gateway API`, `oauth2-proxy` SSO, `PostgreSQL`, `MinIO S3`, `Prometheus + Grafana + Alertmanager + Loki`, `ArgoCD`).
- **Bare-Metal сервер (`gpu-node-01`):** Ubuntu LTS, Threadripper PRO 7975WX, 256 GB ECC, **2 × NVIDIA RTX PRO 6000 Blackwell 96 GB**, 4 TB NVMe Gen5 (`vLLM`, `ocr-layout-svc`, `localtr-api`, `Redis`).

---

## Этап 1. Предварительные требования ОС и сети (на ВСЕХ нодах кластера)

> Выполняется на **всех** нодах: `k8s-cp-01`, `k8s-infra-01`, `gpu-node-01`.

### 1.1. Уникальные `hostname`, MAC/product_uuid и статические IP
Kubernetes идентифицирует каждую ноду по `hostname`, MAC-адресу и `/sys/class/dmi/id/product_uuid` (при клонировании ВМ в VMware убедитесь, что UUID перегенерирован).

Задайте статический IP в `/etc/netplan/50-cloud-init.yaml` (пример для `k8s-cp-01` — `10.50.10.21`) и добавьте все хосты в `/etc/hosts`:
```bash
cat <<'EOF' | sudo tee -a /etc/hosts
10.50.10.20 k8s-api.corp.local
10.50.10.21 k8s-cp-01
10.50.10.31 k8s-infra-01
10.50.10.50 gpu-node-01
EOF
```

### 1.2. Обязательное отключение `swap`
По требованиям `kubelet` (`Installing kubeadm`):
```bash
sudo swapoff -a
sudo sed -i '/\sswap\s/s/^/#/' /etc/fstab
free -h   # Строка Swap должна показывать 0B
```

### 1.3. Модули ядра и параметры `sysctl` (раздел *Container Runtimes*)
```bash
cat <<'EOF' | sudo tee /etc/modules-load.d/k8s.conf
overlay
br_netfilter
EOF

sudo modprobe overlay
sudo modprobe br_netfilter

cat <<'EOF' | sudo tee /etc/sysctl.d/k8s.conf
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
fs.inotify.max_user_watches         = 1048576
fs.inotify.max_user_instances       = 8192
EOF

sudo sysctl --system
```
Проверка:
```bash
lsmod | grep -E 'br_netfilter|overlay'
sysctl net.bridge.bridge-nf-call-iptables net.ipv4.ip_forward
```

### 1.4. Порты и фаервол `nftables` (по таблице *Check required ports* из документации Kubernetes)

| Узел | Обязательные порты (внутри серверной сети) | Для чего |
|---|---|---|
| **Control Plane** | `6443/tcp` | Kubernetes API server |
| **Control Plane** | `2379-2380/tcp` | `etcd` server client API |
| **Control Plane** | `10250/tcp`, `10259/tcp`, `10257/tcp` | `kubelet`, `kube-scheduler`, `kube-controller-manager` |
| **Worker Nodes** | `10250/tcp`, `10256/tcp` | `kubelet`, `kube-proxy` |
| **Worker Nodes** | `30000-32767/tcp` | `NodePort` Services |
| **CNI (Cilium / Calico)** | `8472/udp`, `4240/tcp` (Cilium) или `179/tcp`, `4789/udp`, `5473/tcp` (Calico) | Межнодовая сеть подов |
| **Вход пользователей** | `443/tcp` | Gateway API (`translator.corp.local`) |

Пример безопасного `/etc/nftables.conf` (закрывает всё снаружи, разрешает серверную сеть и подсети K8s):
```bash
sudo apt-get update && sudo apt-get install -y nftables
cat <<'EOF' | sudo tee /etc/nftables.conf
#!/usr/sbin/nft -f
flush ruleset

table inet host_filter {
  chain input {
    type filter hook input priority 0; policy drop;
    iifname "lo" accept
    ct state established,related accept
    ip protocol icmp accept
    ip saddr 10.50.10.0/24 accept
    ip saddr 10.244.0.0/16 accept
    ip saddr 10.96.0.0/12 accept
    tcp dport { 22, 443, 6443 } accept
  }
  chain forward {
    type filter hook forward priority 0; policy accept;
  }
  chain output {
    type filter hook output priority 0; policy accept;
  }
}
EOF
sudo systemctl enable --now nftables
```

---

## Этап 2. Установка Container Runtime (`containerd`) + `SystemdCgroup`

По официальному гайду *Container Runtimes*: `kubelet` работает через `systemd` cgroup driver (`cgroups v2`), поэтому `containerd` **обязательно** переводится на `SystemdCgroup = true`.

```bash
sudo apt-get update && sudo apt-get install -y containerd ca-certificates curl gnupg

sudo mkdir -p /etc/containerd
containerd config default | sudo tee /etc/containerd/config.toml > /dev/null

# Работает как для containerd 1.7 (io.containerd.grpc.v1.cri), так и для 2.0+ (io.containerd.cri.v1.runtime)
sudo sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
grep -n "SystemdCgroup" /etc/containerd/config.toml   # Должно показать true!

sudo systemctl restart containerd
sudo systemctl enable containerd
```

*(Если на `gpu-node-01` ставится **NVIDIA GPU Operator** — он сам донастроит `nvidia-container-runtime` в `containerd`. Если без GPU Operator, вручную ставится `nvidia-container-toolkit` и `sudo nvidia-ctk runtime configure --runtime=containerd && sudo systemctl restart containerd`.)*

---

## Этап 3. Подготовка физического GPU-сервера (`gpu-node-01`)

Выполняется **только на `gpu-node-01`** (до `kubeadm join`):

1. **Драйвер NVIDIA Blackwell (`570+`, поддержка CUDA 12.8+ / `sm_120`):**
   ```bash
   sudo apt-get update && sudo apt-get install -y nvidia-driver-570-server nvidia-utils-570-server
   sudo systemctl enable --now nvidia-persistenced
   sudo reboot
   ```
   После перезагрузки проверь `nvidia-smi` — должны определяться обе **RTX PRO 6000 Blackwell 96 GB**.

2. **Подготовка 4 TB PCIe Gen5 NVMe под кэш весов моделей:**
   ```bash
   # Проверь имя диска через lsblk / nvme list (например, /dev/nvme1n1)
   sudo mkfs.xfs -f /dev/nvme1n1
   sudo mkdir -p /mnt/nvme-models/hf-cache
   echo "/dev/nvme1n1 /mnt/nvme-models xfs defaults,noatime,nodiratime 0 0" | sudo tee -a /etc/fstab
   sudo mount -a
   ```

---

## Этап 4. Установка `kubeadm`, `kubelet`, `kubectl` (`pkgs.k8s.io`)

Выполняется **на всех нодах кластера** (по официальной инструкции `Installing kubeadm` для `v1.34`):

```bash
sudo apt-get update
sudo apt-get install -y apt-transport-https ca-certificates curl gpg

sudo mkdir -p -m 755 /etc/apt/keyrings
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.34/deb/Release.key \
  | sudo gpg --dearmor -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
sudo chmod 644 /etc/apt/keyrings/kubernetes-apt-keyring.gpg

echo 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.34/deb/ /' \
  | sudo tee /etc/apt/sources.list.d/kubernetes.list
sudo chmod 644 /etc/apt/sources.list.d/kubernetes.list

sudo apt-get update
sudo apt-get install -y kubelet kubeadm kubectl
sudo apt-mark hold kubelet kubeadm kubectl

sudo systemctl enable --now kubelet
```
*(До `kubeadm init` / `join` служба `kubelet` будет перезапускаться в цикле ожидания конфига — это штатное поведение по документации Kubernetes.)*

---

## Этап 5. Инициализация кластера (`kubeadm init` с декларативным конфигом)

Вместо длинных CLI-флагов официальная документация *Creating a cluster with kubeadm* рекомендует использовать конфиг `kubeadm-config.yaml` (это фиксирует `controlPlaneEndpoint`, `cgroupDriver: systemd`, `podSubnet` и `certSANs` для будущей отказоустойчивости).

### 5.1. Создай `kubeadm-config.yaml` на `k8s-cp-01`
```yaml
apiVersion: kubeadm.k8s.io/v1beta4
kind: InitConfiguration
localAPIEndpoint:
  advertiseAddress: "10.50.10.21"
  bindPort: 6443
nodeRegistration:
  criSocket: "unix:///run/containerd/containerd.sock"
---
apiVersion: kubeadm.k8s.io/v1beta4
kind: ClusterConfiguration
kubernetesVersion: "v1.34.1"
clusterName: "corp-ai-prod"
controlPlaneEndpoint: "k8s-api.corp.local:6443"
networking:
  podSubnet: "10.244.0.0/16"
  serviceSubnet: "10.96.0.0/12"
apiServer:
  certSANs:
    - "k8s-api.corp.local"
    - "10.50.10.20"
    - "10.50.10.21"
    - "127.0.0.1"
---
apiVersion: kubelet.config.k8s.io/v1beta1
kind: KubeletConfiguration
cgroupDriver: "systemd"
```

### 5.2. Запуск `kubeadm init` (только на `k8s-cp-01`)
```bash
# Предварительная проверка, что все системные условия выполнены:
sudo kubeadm init phase preflight --config kubeadm-config.yaml

# Инициализация:
sudo kubeadm init --config kubeadm-config.yaml
```
Настройка `kubectl` для пользователя:
```bash
mkdir -p $HOME/.kube
sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config
sudo chown $(id -u):$(id -g) $HOME/.kube/config
```

### 5.3. Подключение воркеров (`k8s-infra-01` и `gpu-node-01`)
На `k8s-cp-01` получи команду join:
```bash
kubeadm token create --print-join-command
```
Выполни её с `sudo` на **`k8s-infra-01`** и **`gpu-node-01`**.  
*(Если нужно масштабировать Control Plane до 3 HA-мастеров: запусти `sudo kubeadm init phase upload-certs --upload-certs` на `k8s-cp-01` и добавь флаг `--control-plane --certificate-key <KEY>` при `join` на `k8s-cp-02`/`03`.)*

### 5.4. Разметка ролей и изоляция GPU-ноды (Taints & Labels)
```bash
# VMware Infra/Data/Observability нода:
kubectl label node k8s-infra-01 workload-type=cpu role=infra

# Bare-Metal GPU нода:
kubectl label node gpu-node-01 accelerator=nvidia-rtx-pro-6000-blackwell workload-type=gpu
kubectl taint node gpu-node-01 nvidia.com/gpu=present:NoSchedule
```
> **Зачем `NoSchedule` taint:** гарантирует, что ни один посторонний под (мониторинг, база данных, случайный контейнер) не попадёт на физический GPU-сервер без явного `toleration`.

---

## Этап 6. Установка CNI (сеть подов), Storage, GPU Operator и Gateway

До установки CNI все ноды находятся в `NotReady`, а `CoreDNS` — в `Pending`.

### 6.1. Установка CNI (**Вариант А: Cilium** — рекомендован под наш стек с Gateway API)
```bash
curl https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
kubectl apply -f https://github.com/kubernetes-sigs/gateway-api/releases/download/v1.2.1/standard-install.yaml

helm repo add cilium https://helm.cilium.io/ && helm repo update
helm upgrade --install cilium cilium/cilium --version 1.16.5 \
  --namespace kube-system \
  --set ipam.operator.clusterPoolIPv4PodCIDRList="{10.244.0.0/16}" \
  --set gatewayAPI.enabled=true \
  --set l2announcements.enabled=true \
  --set externalIPs.enabled=true \
  --set hubble.enabled=true \
  --set hubble.ui.enabled=true
```
*(**Вариант Б: Calico** — если выбрана связка Calico + MetalLB + Istio из учебного трека: ставь `tigera-operator.yaml` + `custom-resources.yaml` с `cidr: 10.244.0.0/16`.)*

Проверка кластера:
```bash
kubectl get nodes -o wide            # Все ноды должны стать Ready!
kubectl -n kube-system get pods      # CoreDNS и CNI должны быть Running
```

### 6.2. Динамический StorageClass (для БД, MinIO и мониторинга на `k8s-infra-01`)
Для теста или одного узла VMware `local-path-provisioner` (для HA-хранилища в vSphere ставится `vSphere CSI` или `Longhorn`):
```bash
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.30/deploy/local-path-storage.yaml
kubectl patch storageclass local-path -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```

### 6.3. Установка `NVIDIA GPU Operator` (на `gpu-node-01`)
Так как драйвер `570+` мы уже поставили на хост на Этапе 3, отключаем установку драйвера из контейнера (`driver.enabled=false`) — оператор автоматически поднимет `nvidia-container-toolkit`, `k8s-device-plugin` и `dcgm-exporter`:
```bash
helm repo add nvidia https://helm.ngc.nvidia.com/nvidia && helm repo update
helm upgrade --install gpu-operator nvidia/gpu-operator \
  --namespace gpu-operator --create-namespace \
  --set driver.enabled=false \
  --set toolkit.enabled=true
```
Проверка, что Kubernetes увидел обе 96 GB карты:
```bash
kubectl describe node gpu-node-01 | grep -A 5 "Allocatable:"
# Должно быть: nvidia.com/gpu: 2
```

---

## Этап 7. Развёртывание нашего корпоративного стека (`deploy/k8s/`)

Когда фундамент (`kubeadm` + `CNI` + `StorageClass` + `GPU Operator`) готов:
1. Подними на `k8s-infra-01` стек наблюдаемости (`kube-prometheus-stack` + `Loki` + `Promtail`) и `ArgoCD`.
2. Примени манифесты из [`deploy/k8s/overlays/prod/`](../k8s/overlays/prod/kustomization.yaml) (или подключи их через [`argocd-app-prod.yaml`](../gitops/argocd-app-prod.yaml)):
   - `storage-nvme.yaml` свяжет 4 TB NVMe Gen5 на `gpu-node-01` с `vLLM`.
   - `postgres-redis-minio.yaml` развернёт `PostgreSQL` и `MinIO` на `k8s-infra-01`, а `Redis` — на `gpu-node-01`.
   - `vllm-translation.yaml` (GPU #0) и `vllm-vision-ocr.yaml` (GPU #1) займут по 1 карте RTX PRO 6000.
   - `localtr-api.yaml` и `ocr-layout-service.yaml` поднимутся рядом на `gpu-node-01`.
   - `gateway-sso.yaml` опубликует `https://translator.corp.local` через `Gateway API` и `oauth2-proxy` на VIP `10.50.10.60`.

---

## Этап 8. Эксплуатация и плановое обновление `kubeadm` (Day-2)

- **Проверка сроков сертификатов:** `sudo kubeadm certs check-expiration` (продление: `sudo kubeadm certs renew all`).
- **Резервное копирование `etcd` (на `k8s-cp-01`):**
  ```bash
  ETCDCTL_API=3 etcdctl snapshot save /var/backups/etcd-$(date +%F).db \
    --endpoints=https://127.0.0.1:2379 \
    --cacert=/etc/kubernetes/pki/etcd/ca.crt \
    --cert=/etc/kubernetes/pki/etcd/server.crt \
    --key=/etc/kubernetes/pki/etcd/server.key
  ```
- **Безопасный апгрейд версии Kubernetes:** `apt-mark unhold kubeadm && apt-get update && apt-get install -y kubeadm=1.35.x-* && sudo kubeadm upgrade apply v1.35.x`, затем `kubectl drain <node>` → обновление `kubelet`/`kubectl` → `kubectl uncordon <node>`.
