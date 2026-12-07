# Мастер-руководство: Kubernetes (`kubeadm`) + Calico + Prometheus/Grafana + CPU LLM + GitLab/ArgoCD + Istio + OpenTelemetry/Jaeger/Loki

Полное пошаговое руководство по ручному развёртыванию промышленного полигона с нуля на **5 ВМ Ubuntu 26.04.1 LTS** в VMware Workstation.  
К каждой команде и компоненту даны **пояснение «что делает»**, **техническое обоснование «почему именно так»** и **аргументация для защиты перед ИТ/ИБ/руководством**.

---

## Топология и распределение ролей (5 ВМ)

| Хост | IP | vCPU / RAM / Disk | Роль и состав |
|---|---|---|---|
| `mgmt-01` | `192.168.92.10` | 2 vCPU / 2 GB / 25 GB | Машина управления (Bastion/Deploy): `terraform`, `ansible`, `kubectl v1.36`, `helm`, `istioctl` |
| `k8s-cp-01` | `192.168.92.21` | 4 vCPU / 6 GB / 40 GB | Control Plane: `etcd`, `kube-apiserver`, `kube-controller-manager`, `kube-scheduler` (+ системные `kubelet`, `kube-proxy`, `coredns`, `calico-node`) |
| `k8s-infra-01` | `192.168.92.31` | 6 vCPU / 14 GB / 80 GB | Infra-нода (`role=infra`): `Prometheus`, `Grafana`, `Alertmanager`, `Loki`, `Jaeger`, `OTel Collector`, `MinIO` (S3 для `tfstate`), `ArgoCD`, `Kiali`, `MetalLB`, `istio-ingressgateway` |
| `k8s-worker-01` | `192.168.92.50` | 8 vCPU / 14 GB / 60 GB | App-нода (`role=app`): `llama-cpu` (LLM на CPU), `llm-gateway-api` (`v1`/`v2`), sidecar `istio-proxy` (Envoy), `Promtail` |
| `devops-01` | `192.168.92.60` | 4 vCPU / 12 GB / 60 GB | Внешний контур CI/CD: `GitLab CE` + `Container Registry` + `GitLab Runner` |

---

## Ментальная модель: как все слои связаны между собой

Чтобы не выполнять команды «вслепую», представь систему как **пятиэтажное здание**, где каждый следующий этаж опирается на предыдущий:

1. **Этаж 1 — ОС и сеть (`netplan`, `/etc/hosts`, `nftables`, `containerd`):** даём машинам постоянные IP, выключаем `swap`, закрываем лишние порты и настраиваем единый движок контейнеров (`systemd` cgroup). *Без этого кластер даже не стартует.*
2. **Этаж 2 — Мозг и скелет Kubernetes (`kubeadm`, `Calico`, `local-path`, `MetalLB`):** `kubeadm` поднимает мозг (`etcd`, `apiserver`, `scheduler`, `controller-manager`), `Calico` соединяет поды разных нод сетью, `local-path` даёт диски (PVC), а `MetalLB` выдаёт внешние IP из сети VMware.
3. **Этаж 3 — Наблюдатель (`Prometheus + Grafana` на `k8s-infra-01`):** сначала ставим глаза и уши на отдельную ноду, чтобы сразу видеть здоровье кластера.
4. **Этаж 4 — Полезная нагрузка и доставка (`CPU LLM` + `GitLab` + `ArgoCD`):** поднимаем живой сервис перевода и автоматизируем его обновление через Git (никаких ручных `kubectl apply` в проде).
5. **Этаж 5 — Умная сеть и рентген (`Istio` + `Loki` + `OTel/Jaeger`):** `Istio` заворачивает трафик между подами в mTLS и даёт канарейку 90/10, `Loki` собирает логи, а `OpenTelemetry + Jaeger` рисуют полную карту задержек одного запроса.

```mermaid
flowchart LR
    U["Твой браузер / curl"] -->|"1. IP от MetalLB (.80)"| GW["Istio IngressGateway (k8s-infra-01)"]
    GW -->|"2. Canary 90/10 + mTLS STRICT"| API["llm-gateway-api + Envoy (k8s-worker-01)"]
    API -->|"3. HTTP + заголовок traceparent"| LLM["llama-cpu + Envoy (k8s-worker-01)"]
    API -.->|"Метрики /metrics"| PROM["Prometheus (k8s-infra-01)"]
    API -.->|"JSON-логи с trace_id"| LOKI["Promtail -> Loki (k8s-infra-01)"]
    API -.->|"Спаны OTLP :4317"| OTEL["OTel Collector -> Jaeger (k8s-infra-01)"]
```

---

## Этап 0. Сеть и подготовка ОС (`VMware` + `netplan` + `/etc/hosts`)

> Выполняется **на всех 4 ВМ**.

### 0.1. Проверка имени сетевого интерфейса и статический IP (`netplan`)
```bash
# Узнаём точное имя сетевого адаптера (в VMware это обычно ens33 для e1000e или ens160 для vmxnet3)
ip -br link
```
На каждой ВМ правим `/etc/netplan/50-cloud-init.yaml` (пример для `k8s-cp-01` с IP `.21`; для остальных ставим `.31`, `.50`, `.60`):
```yaml
network:
  version: 2
  ethernets:
    ens33:
      dhcp4: false
      addresses: [192.168.92.21/24]
      routes:
        - to: default
          via: 192.168.92.2
      nameservers:
        addresses: [8.8.8.8, 1.1.1.1]
```
```bash
sudo chmod 600 /etc/netplan/50-cloud-init.yaml && sudo netplan apply
```
- **Почему именно так:** `chmod 600` убирает предупреждение `Permissions for ... are too open`. Статический IP фиксируется до запуска `kubeadm`, так как сертификаты `kube-apiserver` и кластер `etcd` жестко привязываются к IP ноды; смена адреса по DHCP ломает Control Plane.
- **Как аргументировать:** инфраструктурные ноды и балансировщик в серверной сети обязаны иметь детерминированные адреса, не зависящие от аренды DHCP.

### 0.2. Локальное разрешение имён нод (`/etc/hosts`) и настройка `mgmt-01`
```bash
cat <<'EOF' | sudo tee -a /etc/hosts
192.168.92.10 mgmt-01
192.168.92.21 k8s-cp-01
192.168.92.31 k8s-infra-01
192.168.92.50 k8s-worker-01
192.168.92.60 devops-01
EOF
```
Все остальные шаги (`Terraform`, `Ansible`, `kubectl`, `helm`, `istioctl`) выполняются с выделенной машины управления **`mgmt-01`** (подготовка — скриптом `~/scope1-iac/bootstrap-mgmt.sh`).
- **Почему именно так:** ноды кластера и `devops-01` общаются напрямую по серверным IP, не делая лишних DNS-запросов вовне. Внутри самого кластера поды используют встроенный **CoreDNS** (`*.svc.cluster.local`). Выделенная `mgmt-01` играет роль Bastion-хоста в том же L2-сегменте.
- **Как аргументировать:** кластер остаётся полностью работоспособным, даже если внешний корпоративный DNS-сервер временно недоступен, а точка администрирования изолирована от GitLab и рабочих нод.

---

## Этап 1. Системная подготовка нод под Kubernetes (`cp-01`, `infra-01`, `worker-01`)

### 1.1. Отключение `swap`
```bash
sudo swapoff -a
sudo sed -i '/\sswap\s/s/^/#/' /etc/fstab
```
- **Почему именно так:** `kubelet` по умолчанию отказывается стартовать при включённом `swap` (а `sed` комментирует строку в `fstab`, чтобы `swap` не вернулся после перезагрузки).
- **Как аргументировать:** в Kubernetes квоты и лимиты памяти (`resources.limits.memory`) должны гарантировать предсказуемый OOMKill/eviction, а уход подов в `swap` делает задержки непредсказуемыми и обрушивает производительность.

### 1.2. Модули ядра и параметры `sysctl`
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
- **Почему именно так:** `overlay` нужен для файловой системы контейнеров `containerd` (OverlayFS), `br_netfilter` и `bridge-nf-call-iptables` позволяют Linux-мосту передавать пакеты через фильтры/NAT (`kube-proxy`/Calico), `ip_forward` разрешает маршрутизацию между сетями подов и хоста, а `inotify` предотвращает ошибку `too many open files` у агентов логов (`Promtail`) и `kubelet`.
- **Как аргументировать:** это официальные требования Kubernetes (CRI/CNI) без которых сетевая связность `Pod-to-Pod` и `Service` работать не будет.

### 1.3. Хостовый фаервол `nftables` (без ручного NAT!)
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

    # Весь служебный трафик внутри серверной подсети и сетей K8s/Calico
    ip saddr 192.168.92.0/24 accept
    ip saddr 10.244.0.0/16 accept
    ip saddr 10.96.0.0/12 accept

    # Внешние точки входа: SSH, HTTP/HTTPS (Istio Gateway), K8s API
    tcp dport { 22, 80, 443, 6443 } accept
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
- **Почему именно так:** `nftables` используется **только как хостовый фаервол** (`policy drop` по умолчанию для входящего трафика), а `chain forward` оставлен в `accept`, чтобы не блокировать транзитный трафик подов и Calico (`BGP 179/tcp`, `VXLAN 4789/udp`, `IP-in-IP`, `kubelet 10250`, `Istio 15012/15017`). Ручной NAT в `nftables` мы не пишем — им управляет `kube-proxy`/CNI.
- **Как аргументировать:** принцип минимальных привилегий (ИБ) — снаружи серверной сети закрыты все лишние порты, включая `etcd` (2379) и `kubelet` (10250), но при этом межнодовая сеть кластера не сломана.

### 1.4. Установка `containerd` и настройка `SystemdCgroup`
```bash
sudo apt-get install -y containerd apt-transport-https ca-certificates curl gpg
sudo mkdir -p /etc/containerd
containerd config default | sudo tee /etc/containerd/config.toml > /dev/null
sudo sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
sudo systemctl restart containerd && sudo systemctl enable containerd
```
- **Почему именно так:** На Ubuntu 24.04 (cgroups v2) `kubelet` использует `systemd` в качестве менеджера cgroup. Если в `containerd` оставить `SystemdCgroup = false` (`cgroupfs`), два процесса начинают конфликтовать за дерево cgroups, и поды Control Plane падают в `CrashLoopBackOff`.
- **Как аргументировать:** единый `systemd` cgroup-драйвер — обязательное условие стабильности K8s при нагрузке и нехватке памяти.

---

## Этап 2. Установка `kubeadm`, `Calico`, `StorageClass` и `MetalLB`

### 2.1. Установка бинарников `kubelet`, `kubeadm`, `kubectl` (`v1.36`, на все 3 K8s-ноды)
```bash
sudo mkdir -p -m 755 /etc/apt/keyrings
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.36/deb/Release.key | sudo gpg --dearmor --yes -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
echo 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.36/deb/ /' | sudo tee /etc/apt/sources.list.d/kubernetes.list
sudo apt-get update && sudo apt-get install -y kubelet kubeadm kubectl
sudo apt-mark hold kubelet kubeadm kubectl
```
- **Почему именно так:** `apt-mark hold` замораживает минорную версию `1.36` (актуальная стабильная ветка N-1 под Ubuntu 26.04.1 LTS), запрещая `apt upgrade` случайно обновить `kubelet` в обход процедуры планового апгрейда `kubeadm upgrade`.
- **Как аргументировать:** управляемость обновлений — в продакшене версия Control Plane и воркеров должна обновляться строго синхронно и контролируемо.

### 2.2. Инициализация Control Plane (только на `k8s-cp-01`)
```bash
sudo kubeadm init \
  --apiserver-advertise-address=192.168.92.21 \
  --pod-network-cidr=10.244.0.0/16 \
  --service-cidr=10.96.0.0/12
```
```bash
mkdir -p $HOME/.kube
sudo cp -i /etc/kubernetes/admin.conf $HOME/.kube/config
sudo chown $(id -u):$(id -g) $HOME/.kube/config
```
- **Почему именно так:** явно передаётся `--pod-network-cidr=10.244.0.0/16` (вместо дефолтного `192.168.0.0/16` у Calico), чтобы сеть подов гарантированно не пересеклась с корпоративными сетями `192.168.x.x` и VMware-подсетью `192.168.92.0/24`.
- **Как аргументировать:** исключение IP-конфликтов между кластером и офисной/серверной сетью.

### 2.3. Подключение воркеров и разметка ролей
На `k8s-cp-01` сгенерируй (или возьми из вывода `init`) команду подключения и выполни её с `sudo` на `k8s-infra-01` и `k8s-worker-01`:
```bash
kubeadm token create --print-join-command
```
После присоединения на `k8s-cp-01` разметь ноды:
```bash
kubectl label node k8s-infra-01 role=infra
kubectl label node k8s-worker-01 role=app
```
- **Почему именно так:** метки `role=infra` и `role=app` жёстко разделяют «наблюдателя и хранилище» от «вычислительного воркера».
- **Как аргументировать:** при сбое или перезагрузке прикладной ноды мониторинг, логи и CI/CD-контроллер остаются живыми на `k8s-infra-01`.

### 2.4. Установка CNI `Calico` (на `mgmt-01` / `k8s-cp-01`)
```bash
kubectl create -f https://raw.githubusercontent.com/projectcalico/calico/v3.33.1/manifests/operator-crds.yaml
kubectl create -f https://raw.githubusercontent.com/projectcalico/calico/v3.33.1/manifests/tigera-operator.yaml
curl -fsSLO https://raw.githubusercontent.com/projectcalico/calico/v3.33.1/manifests/custom-resources.yaml
sed -i 's|192.168.0.0/16|10.244.0.0/16|' custom-resources.yaml
kubectl apply -f custom-resources.yaml
```
Проверка готовности нод и встроенного **CoreDNS**:
```bash
kubectl get nodes -o wide
kubectl -n kube-system get pods -l k8s-app=kube-dns
```
- **Почему именно так:** до установки CNI ноды висят в `NotReady`, а `CoreDNS` в `Pending`. Выбран **Calico** (через `tigera-operator`), так как это промышленный стандарт совместимый с Istio, поддерживающий как BGP/IP-in-IP/VXLAN, так и строгие `NetworkPolicy`.
- **Как аргументировать:** Calico обеспечивает единый сетевой стек для L3/L4-изоляции (`NetworkPolicy`) поверх которого бесшовно ложится L7-управление трафиком через `Istio`.

### 2.5. Установка `local-path-provisioner` (StorageClass по умолчанию)
```bash
kubectl apply -f https://raw.githubusercontent.com/rancher/local-path-provisioner/v0.0.30/deploy/local-path-storage.yaml
kubectl patch storageclass local-path -p '{"metadata":{"annotations":{"storageclass.kubernetes.io/is-default-class":"true"}}}'
```
- **Почему именно так:** `kubeadm` из коробки **не ставит** драйвер томов (`StorageClass`). Без него любые stateful-поды (Prometheus, Grafana, Loki, PostgreSQL, MinIO) навсегда застрянут в `Pending` с ошибкой `no persistent volumes available`.
- **Как аргументировать:** минимальный, но надёжный локальный провижинер для динамического создания `PVC` на стенде; в боевом vSphere вместо него можно подключить `vSphere CSI` / `Longhorn`.

### 2.6. Установка `MetalLB` (L2 LoadBalancer в серверной сети)
```bash
kubectl apply -f https://raw.githubusercontent.com/metallb/metallb/v0.14.9/config/manifests/metallb-native.yaml
kubectl -n metallb-system rollout status deployment/controller
```
Создай `metallb-pool.yaml` и примени (`kubectl apply -f metallb-pool.yaml`):
```yaml
apiVersion: metallb.io/v1beta1
kind: IPAddressPool
metadata:
  name: lab-pool
  namespace: metallb-system
spec:
  addresses:
    - 192.168.92.80-192.168.92.89
---
apiVersion: metallb.io/v1beta1
kind: L2Advertisement
metadata:
  name: lab-l2
  namespace: metallb-system
spec:
  ipAddressPools:
    - lab-pool
```
- **Почему именно так:** в облаках `Service type: LoadBalancer` выдаёт IP облачный провайдер; на bare-metal/VMware без MetalLB сервисы `LoadBalancer` вечно висят в `<pending>`. MetalLB в L2-режиме отвечает по ARP за адреса `.80–.89` в вашей подсети.
- **Как аргументировать:** позволяет публиковать `Istio IngressGateway`, `Grafana`, `ArgoCD` по нормальным выделенным IP на стандартных портах `80/443`, без костыльных `NodePort` вида `:31452`.

### 2.7. Развёртывание `MinIO` (S3) на `k8s-infra-01` и перенос `terraform.tfstate` в S3
Создай `minio-infra.yaml` (`kubectl apply -f minio-infra.yaml`):
```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: storage
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: minio-pvc
  namespace: storage
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests:
      storage: 20Gi
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: minio
  namespace: storage
spec:
  replicas: 1
  selector:
    matchLabels:
      app: minio
  template:
    metadata:
      labels:
        app: minio
    spec:
      nodeSelector:
        role: infra
      containers:
        - name: minio
          image: pgsty/silo:RELEASE.2026-12-07T07-00-00Z
          args: ["server", "/data", "--console-address", ":9001"]
          env:
            - name: MINIO_ROOT_USER
              value: "tfadmin"
            - name: MINIO_ROOT_PASSWORD
              value: "ChangeMeStrongS3Pass!"
          ports:
            - containerPort: 9000
            - containerPort: 9001
          volumeMounts:
            - name: data
              mountPath: /data
      volumes:
        - name: data
          persistentVolumeClaim:
            claimName: minio-pvc
---
apiVersion: v1
kind: Service
metadata:
  name: minio-s3
  namespace: storage
spec:
  type: LoadBalancer
  loadBalancerIP: 192.168.92.85
  selector:
    app: minio
  ports:
    - name: s3
      port: 9000
      targetPort: 9000
    - name: console
      port: 9001
      targetPort: 9001
```
Создай бакет `terraform-state` в консоли MinIO (`http://192.168.92.85:9001`), затем на **`mgmt-01`**:
1. Раскомментируй блок `backend "s3"` в `~/scope1-iac/terraform/main.tf`.
2. Выполни перенос локального `tfstate` в S3:
   ```bash
   export AWS_ACCESS_KEY_ID="tfadmin"
   export AWS_SECRET_ACCESS_KEY="ChangeMeStrongS3Pass!"
   cd ~/scope1-iac/terraform
   terraform init -migrate-state
   ```
- **Почему именно так:** локальный `terraform.tfstate` нельзя коммитить в Git и нельзя терять при поломке ноутбука/админской ВМ. Миграция в S3 (`use_lockfile = true`) даёт единое версионируемое хранилище состояния с блокировкой от одновременного запуска двумя инженерами.
- **Как аргументировать:** стандарт корпоративного IaC — состояние инфраструктуры живёт отдельно от рабочей станции администратора.

---

## Этап 3. Мониторинг (`Prometheus + Grafana + Alertmanager`) на `k8s-infra-01`

### 3.1. Установка стека мониторинга (`kube-prometheus-stack`)
```bash
# Напрямую скачиваем компактный архив чарта (без огромного index.yaml, который часто даёт timeout)
curl -4 -fL --http1.1 --retry 5 -o /tmp/kps.tgz \
  https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-94.5.0/kube-prometheus-stack-94.5.0.tgz

helm upgrade --install monitoring /tmp/kps.tgz \
  --namespace monitoring --create-namespace \
  --set prometheus.prometheusSpec.nodeSelector.role=infra \
  --set alertmanager.alertmanagerSpec.nodeSelector.role=infra \
  --set grafana.nodeSelector.role=infra \
  --set kubeStateMetrics.nodeSelector.role=infra \
  --set prometheusOperator.nodeSelector.role=infra \
  --set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
  --set prometheus.prometheusSpec.retention=7d \
  --set prometheus.prometheusSpec.storageSpec.volumeClaimTemplate.spec.resources.requests.storage=15Gi \
  --set grafana.service.type=LoadBalancer \
  --set grafana.service.loadBalancerIP=192.168.92.81
```
Получение IP и пароля Grafana:
```bash
kubectl -n monitoring get svc monitoring-grafana
kubectl -n monitoring get secret monitoring-grafana -o jsonpath="{.data.admin-password}" | base64 -d; echo
```
Проверка размещения (`NODE` должен быть строго `k8s-infra-01`, кроме `node-exporter`, который `DaemonSet` на всех нодах):
```bash
kubectl -n monitoring get pods -o wide
```
- **Почему именно так:** привязка всех серверных компонентов (`Prometheus`, `Grafana`, `Alertmanager`) к `role=infra` гарантирует, что мониторинг не конкурирует с LLM за CPU/RAM и переживает падение `k8s-worker-01`.
- **Как аргументировать:** соблюдение базового принципа SRE — система мониторинга и оповещения должна быть изолирована от наблюдаемой рабочей нагрузки.

---

## Этап 4. Сервис с LLM на CPU (`k8s-worker-01`)

### 4.1. Namespace и запуск `llama-cpu` (`Qwen2.5-0.5B-Instruct`)
Создай `llm-app-base.yaml`:
```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: llm-app
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: llm-model-pvc
  namespace: llm-app
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests:
      storage: 5Gi
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: llama-cpu
  namespace: llm-app
spec:
  replicas: 1
  selector:
    matchLabels:
      app: llama-cpu
  template:
    metadata:
      labels:
        app: llama-cpu
    spec:
      nodeSelector:
        role: app
      initContainers:
        - name: fetch-model
          image: curlimages/curl:8.11.0
          command: ["sh", "-c"]
          args:
            - |
              if [ ! -f /models/qwen2.5-0.5b.gguf ]; then
                curl -4 -fL --http1.1 --retry 5 -o /models/qwen2.5-0.5b.gguf \
                  https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf
              fi
          volumeMounts:
            - name: models
              mountPath: /models
      containers:
        - name: llama-server
          image: ghcr.io/ggml-org/llama.cpp:server
          args: ["-m", "/models/qwen2.5-0.5b.gguf", "--host", "0.0.0.0", "--port", "8080", "-c", "2048", "-t", "4"]
          ports:
            - name: http
              containerPort: 8080
          resources:
            requests: { cpu: "1", memory: "1.5Gi" }
            limits:   { cpu: "4", memory: "3Gi" }
          volumeMounts:
            - name: models
              mountPath: /models
      volumes:
        - name: models
          persistentVolumeClaim:
            claimName: llm-model-pvc
---
apiVersion: v1
kind: Service
metadata:
  name: llama-cpu
  namespace: llm-app
spec:
  selector:
    app: llama-cpu
  ports:
    - name: http
      port: 8080
      targetPort: 8080
```
```bash
kubectl apply -f llm-app-base.yaml
```
- **Почему именно так:** `initContainer` скачивает ~400 MB GGUF один раз в `PVC` — при рестарте пода модель стартует мгновенно. Микро-модель `0.5B` на `6` vCPU отвечает за 1–2 секунды, что идеально для нагрузочного тестирования Istio и трассировки без GPU.
- **Как аргументировать:** мы отрабатываем всю микросервисную обвязку вокруг LLM (`OpenAI-compatible HTTP API`, таймауты, ретраи, метрики и трейсинг) на дешёвом CPU-стенде, а в проде меняется только образ `llama.cpp:server` → `vLLM` на RTX PRO 6000.

### 4.2. Микросервис-шлюз `llm-gateway-api` (FastAPI + JSON-логи + `/metrics` + OTel)
Создай в локальной папке `llm-gateway/` два файла (`app.py` и `Dockerfile`), он же пойдёт в GitLab:

`app.py`:
```python
import json, logging, os, time
import httpx
from fastapi import FastAPI
from pydantic import BaseModel
from prometheus_client import Counter, Histogram, make_asgi_app
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

LLM_URL = os.getenv("LLM_URL", "http://llama-cpu.llm-app.svc.cluster.local:8080/v1/chat/completions")
OTEL_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
APP_VERSION = os.getenv("APP_VERSION", "v1")

if OTEL_ENDPOINT:
    provider = TracerProvider(resource=Resource.create({"service.name": "llm-gateway-api", "service.version": APP_VERSION}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=OTEL_ENDPOINT, insecure=True)))
    trace.set_tracer_provider(provider)
    HTTPXClientInstrumentor().instrument()

log = logging.getLogger("llm-gateway")
logging.basicConfig(level=logging.INFO, format="%(message)s")

REQS = Counter("llm_gateway_requests_total", "Total requests", ["version", "status"])
LAT = Histogram("llm_gateway_latency_seconds", "Request latency", ["version"])

app = FastAPI()
app.mount("/metrics", make_asgi_app())
if OTEL_ENDPOINT:
    FastAPIInstrumentor.instrument_app(app)

class PromptIn(BaseModel):
    text: str

@app.get("/healthz")
def healthz():
    return {"status": "ok", "version": APP_VERSION}

@app.post("/translate")
async def translate(body: PromptIn):
    t0 = time.perf_counter()
    span = trace.get_current_span()
    trace_id = format(span.get_span_context().trace_id, "032x") if span.get_span_context().is_valid else "none"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(LLM_URL, json={
                "model": "qwen-cpu",
                "messages": [
                    {"role": "system", "content": "Translate Russian to English concisely."},
                    {"role": "user", "content": body.text},
                ],
                "temperature": 0.1,
                "max_tokens": 128,
            })
            resp.raise_for_status()
            answer = resp.json()["choices"][0]["message"]["content"]
        dt = round(time.perf_counter() - t0, 3)
        REQS.labels(version=APP_VERSION, status="200").inc()
        LAT.labels(version=APP_VERSION).observe(dt)
        log.info(json.dumps({"event": "translated", "version": APP_VERSION, "duration_s": dt, "trace_id": trace_id}))
        return {"translation": answer, "version": APP_VERSION, "duration_s": dt, "trace_id": trace_id}
    except Exception as exc:
        REQS.labels(version=APP_VERSION, status="500").inc()
        log.error(json.dumps({"event": "error", "error": str(exc), "trace_id": trace_id}))
        raise
```
- **Почему именно так:** один компактный сервис сразу даёт: 1) `/metrics` для Prometheus, 2) структурированный JSON в `stdout` с `trace_id` для Loki, 3) авто-проброс заголовка `traceparent` через `HTTPXClientInstrumentor` в Istio/Jaeger и 4) переменную `APP_VERSION` (`v1`/`v2`) для демонстрации Canary-выкатки в Istio.
- **Как аргументировать:** единый стандарт наблюдаемости (Three Pillars: Metrics + Logs + Traces) заложен в код приложения с первого дня.

`Dockerfile` для `llm-gateway-api`:
```dockerfile
FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir \
    fastapi==0.115.6 uvicorn[standard]==0.34.0 httpx==0.28.1 \
    prometheus-client==0.21.1 \
    opentelemetry-api==1.29.0 opentelemetry-sdk==1.29.0 \
    opentelemetry-exporter-otlp-proto-grpc==1.29.0 \
    opentelemetry-instrumentation-fastapi==0.50b0 \
    opentelemetry-instrumentation-httpx==0.50b0
COPY app.py .
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
```

Манифест `llm-gateway-k8s.yaml` (`Deployment` для `v1`/`v2` + `Service` с обязательным именем порта `http` для Istio):
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: llm-gateway-api-v1
  namespace: llm-app
spec:
  replicas: 1
  selector:
    matchLabels:
      app: llm-gateway-api
      version: v1
  template:
    metadata:
      labels:
        app: llm-gateway-api
        version: v1
      annotations:
        prometheus.io/scrape: "true"
        prometheus.io/port: "8000"
        prometheus.io/path: "/metrics"
    spec:
      nodeSelector:
        role: app
      containers:
        - name: api
          image: 192.168.92.60:5050/root/llm-gateway:v1
          env:
            - name: APP_VERSION
              value: "v1"
            - name: OTEL_EXPORTER_OTLP_ENDPOINT
              value: "http://otel-collector.monitoring.svc.cluster.local:4317"
          ports:
            - name: http
              containerPort: 8000
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: llm-gateway-api-v2
  namespace: llm-app
spec:
  replicas: 1
  selector:
    matchLabels:
      app: llm-gateway-api
      version: v2
  template:
    metadata:
      labels:
        app: llm-gateway-api
        version: v2
    spec:
      nodeSelector:
        role: app
      containers:
        - name: api
          image: 192.168.92.60:5050/root/llm-gateway:v2
          env:
            - name: APP_VERSION
              value: "v2"
            - name: OTEL_EXPORTER_OTLP_ENDPOINT
              value: "http://otel-collector.monitoring.svc.cluster.local:4317"
          ports:
            - name: http
              containerPort: 8000
---
apiVersion: v1
kind: Service
metadata:
  name: llm-gateway-api
  namespace: llm-app
spec:
  selector:
    app: llm-gateway-api
  ports:
    - name: http
      port: 80
      targetPort: 8000
```
- **Почему именно так:** имя порта `name: http` (или `http-*`) критично для **Istio** — без него Envoy видит трафик как сырой TCP и не применяет `VirtualService`/Canary/метрики/трассировку HTTP.

---

## Этап 5. `GitLab CE + Runner` (`devops-01`) и `ArgoCD` (`k8s-infra-01`)

### 5.1. Запуск GitLab CE + Container Registry на `devops-01`
На `devops-01` поставь Docker и подними `docker-compose.yml`:
```yaml
services:
  gitlab:
    image: gitlab/gitlab-ce:17.8.1-ce.0
    hostname: devops-01
    restart: unless-stopped
    ports:
      - "80:80"
      - "5050:5050"
      - "2222:22"
    environment:
      GITLAB_OMNIBUS_CONFIG: |
        external_url 'http://192.168.92.60'
        registry_external_url 'http://192.168.92.60:5050'
        gitlab_rails['registry_enabled'] = true
        puma['worker_processes'] = 2
    volumes:
      - ./gitlab/config:/etc/gitlab
      - ./gitlab/logs:/var/log/gitlab
      - ./gitlab/data:/var/opt/gitlab
```
```bash
docker compose up -d
# Получить временный пароль root (через 2-3 минуты после старта):
docker exec -it $(docker ps -qf name=gitlab) grep 'Password:' /etc/gitlab/initial_root_password
```
На **всех K8s-нодах** включи чтение каталога `certs.d` в `/etc/containerd/config.toml` (в `containerd 2.2` на Ubuntu 26.04 `config_path = ''` по умолчанию пустой!) и добавь `192.168.92.60:5050` в `/etc/containerd/certs.d/192.168.92.60:5050/hosts.toml`, затем перезапусти `containerd`:
```toml
server = "http://192.168.92.60:5050"

[host."http://192.168.92.60:5050"]
  capabilities = ["pull", "resolve"]
```
- **Почему именно так:** вынос GitLab на отдельную ВМ `devops-01` точно имитирует корпоративный контур (CI/CD не живёт внутри самого продакшен-кластера и не падает вместе с ним). `puma['worker_processes'] = 2` экономит RAM на 12 GB ВМ.
- **Как аргументировать:** изоляция контура сборки (CI) от среды исполнения (K8s) по требованиям DevSecOps.

### 5.2. Установка ArgoCD на `k8s-infra-01` (с `mgmt-01`)
```bash
curl -4 -fL --http1.1 --retry 5 -o /tmp/argocd.tgz \
  https://github.com/argoproj/argo-helm/releases/download/argo-cd-10.20.4/argo-cd-10.20.4.tgz

helm upgrade --install argocd /tmp/argocd.tgz \
  --namespace argocd --create-namespace \
  --set global.nodeSelector.role=infra \
  --set server.service.type=LoadBalancer \
  --set server.service.loadBalancerIP=192.168.92.82 \
  --set configs.params."server\.insecure"=true
```
Получение пароля администратора:
```bash
kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath="{.data.password}" | base64 -d; echo
```

### 5.3. Связка GitLab CI/CD → Kaniko → ArgoCD Application
На `devops-01` зарегистрируй GitLab Runner (с Docker executor) и добавь в проект файл `.gitlab-ci.yml`:
```yaml
stages:
  - test
  - build
  - gitops

variables:
  IMAGE: "192.168.92.60:5050/root/llm-gateway:$CI_COMMIT_SHORT_SHA"

lint_and_syntax:
  stage: test
  image: python:3.12-slim
  script:
    - python -m py_compile app.py

build_and_push:
  stage: build
  image:
    name: gcr.io/kaniko-project/executor:v1.23.2-debug
    entrypoint: [""]
  script:
    - /kaniko/executor
      --context "$CI_PROJECT_DIR"
      --dockerfile "$CI_PROJECT_DIR/Dockerfile"
      --destination "$IMAGE"
      --insecure --skip-tls-verify

update_gitops_tag:
  stage: gitops
  image: alpine:3.20
  script:
    - apk add --no-cache git
    - sed -i "s|192.168.92.60:5050/root/llm-gateway:.*|$IMAGE|" k8s/llm-gateway-k8s.yaml
    - git config user.name "GitLab CI" && git config user.email "ci@lab.local"
    - git commit -am "chore: deploy $CI_COMMIT_SHORT_SHA [skip ci]" || true
    - git push "http://oauth2:${GITOPS_TOKEN}@192.168.92.60/root/llm-gateway.git" HEAD:main
```

На `k8s-cp-01` создай `argocd-llm-app.yaml` (`kubectl apply -f argocd-llm-app.yaml`):
```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: llm-app
  namespace: argocd
spec:
  project: default
  source:
    repoURL: http://192.168.92.60/root/llm-gateway.git
    targetRevision: main
    path: k8s
  destination:
    server: https://kubernetes.default.svc
    namespace: llm-app
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```
- **Почему именно так:** ArgoCD реализует **Pull-модель GitOps** — GitLab CI вообще не хранит `kubeconfig` от продакшен-кластера; он просто пушит новый тег образа в Git-репозиторий, а ArgoCD сам подтягивает изменения в кластер. Kaniko собирает образы без опасного privileged DinD.
- **Как аргументировать:** безопасность (у CI-раннера нет админских прав в кластере) и автоматический drift-detection (если кто-то руками поправил манифест в кластере, ArgoCD вернёт его к состоянию из Git).

---

## Этап 6. `Istio Service Mesh` + `Kiali` (поверх Calico)

### 6.1. Установка Istio и включение sidecar-инъекции
```bash
curl -L https://istio.io/downloadIstio | ISTIO_VERSION=1.24.2 sh -
sudo cp istio-1.24.2/bin/istioctl /usr/local/bin/

istioctl install --set profile=default \
  --set values.pilot.nodeSelector.role=infra \
  --set values.gateways.istio-ingressgateway.nodeSelector.role=infra -y

# Включаем автоматическое подселение Envoy-прокси в namespace приложения:
kubectl label namespace llm-app istio-injection=enabled
kubectl -n llm-app rollout restart deployment
kubectl -n llm-app get pods   # Должно стать 2/2 READY (контейнер + istio-proxy)
```
Установка визуализатора **Kiali**:
```bash
kubectl apply -f https://raw.githubusercontent.com/istio/istio/release-1.24/samples/addons/kiali.yaml
kubectl -n istio-system patch svc kiali -p '{"spec":{"type":"LoadBalancer"}}'
```
- **Почему именно так:** `istio-injection=enabled` прозрачно добавляет `Envoy` в каждый под `llm-app` без изменения кода. `istiod` и `ingressgateway` привязаны к `role=infra`, как и весь контрольный контур.
- **Как аргументировать:** разделение ответственности — `Calico` даёт L3/L4-связность между нодами, а `Istio` берёт на себя L7-логику: mTLS между сервисами, таймауты, ретраи, canary-релизы и единую телеметрию.

### 6.2. Применение политик Istio (`Gateway`, `Canary VirtualService`, `STRICT mTLS`, `AuthorizationPolicy`)
Создай `istio-llm-mesh.yaml` и примени (`kubectl apply -f istio-llm-mesh.yaml`):
```yaml
apiVersion: security.istio.io/v1
kind: PeerAuthentication
metadata:
  name: default-strict-mtls
  namespace: llm-app
spec:
  mtls:
    mode: STRICT
---
apiVersion: security.istio.io/v1
kind: AuthorizationPolicy
metadata:
  name: allow-only-gateway-to-llama
  namespace: llm-app
spec:
  selector:
    matchLabels:
      app: llama-cpu
  action: ALLOW
  rules:
    - from:
        - source:
            principals: ["cluster.local/ns/llm-app/sa/default"]
---
apiVersion: networking.istio.io/v1
kind: Gateway
metadata:
  name: llm-gateway
  namespace: llm-app
spec:
  selector:
    istio: ingressgateway
  servers:
    - port: { number: 80, name: http, protocol: HTTP }
      hosts: ["*"]
---
apiVersion: networking.istio.io/v1
kind: DestinationRule
metadata:
  name: llm-gateway-api-dr
  namespace: llm-app
spec:
  host: llm-gateway-api
  subsets:
    - name: v1
      labels: { version: v1 }
    - name: v2
      labels: { version: v2 }
---
apiVersion: networking.istio.io/v1
kind: VirtualService
metadata:
  name: llm-gateway-vs
  namespace: llm-app
spec:
  hosts: ["*"]
  gateways: [llm-gateway]
  http:
    - route:
        - destination: { host: llm-gateway-api, subset: v1 }
          weight: 90
        - destination: { host: llm-gateway-api, subset: v2 }
          weight: 10
      timeout: 60s
      retries:
        attempts: 2
        perTryTimeout: 30s
```
- **Почему именно так:** `PeerAuthentication: STRICT` шифрует весь межсервисный трафик с автоматической ротацией SPIFFE-сертификатов, `AuthorizationPolicy` запрещает любым чужим подам стучаться в `llama-cpu`, а `VirtualService` делит трафик 90/10 между версиями `v1` и `v2`.
- **Как аргументировать:** уровень Zero-Trust безопасности и управляемый выпуск новых моделей/промптов без риска положить весь сервис сразу (Canary-тестирование на 10% трафика).

---

## Этап 7. `Loki` + `OpenTelemetry Collector` + `Jaeger`

### 7.1. Установка `Loki` и `Promtail` (`monitoring` на `k8s-infra-01`)
```bash
helm repo add grafana https://grafana.github.io/helm-charts && helm repo update
helm upgrade --install loki grafana/loki --namespace monitoring \
  --set deploymentMode=SingleBinary --set singleBinary.replicas=1 \
  --set singleBinary.nodeSelector.role=infra \
  --set loki.storage.type=filesystem --set loki.useTestSchema=true \
  --set gateway.enabled=false --set minio.enabled=false

helm upgrade --install promtail grafana/promtail --namespace monitoring \
  --set "config.clients[0].url=http://loki.monitoring.svc.cluster.local:3100/loki/api/v1/push"
```
- **Почему именно так:** `Loki` в `SingleBinary` потребляет < 512 MB RAM (в отличие от тяжёлого ELK/Elasticsearch), а `Promtail` как `DaemonSet` автоматически собирает JSON-логи с обоих воркеров (`llm-gateway-api`, `llama-cpu`, `istio-proxy`).
- **Как аргументировать:** дешёвое централизованное хранение логов и аудита для ИБ и быстрый поиск по `trace_id` прямо из Grafana.

### 7.2. Установка `Jaeger` и `OpenTelemetry Collector`
```bash
# 1. Быстрый Jaeger All-in-One с поддержкой OTLP (gRPC 4317) на k8s-infra-01
kubectl apply -f https://raw.githubusercontent.com/istio/istio/release-1.24/samples/addons/jaeger.yaml
kubectl -n istio-system patch deployment jaeger -p '{"spec":{"template":{"spec":{"nodeSelector":{"role":"infra"}}}}}'
kubectl -n istio-system patch svc tracing -p '{"spec":{"type":"LoadBalancer"}}'

# 2. OpenTelemetry Collector как единая точка приёма от Python-кода и Istio
helm repo add open-telemetry https://open-telemetry.github.io/opentelemetry-helm-charts && helm repo update
helm upgrade --install otel-collector open-telemetry/opentelemetry-collector \
  --namespace monitoring \
  --set mode=deployment \
  --set nodeSelector.role=infra \
  --set "config.exporters.otlp.endpoint=jaeger-collector.istio-system.svc.cluster.local:4317" \
  --set "config.exporters.otlp.tls.insecure=true"
```
Подключение трейсинга Istio через `Telemetry` (отправляет спаны `Envoy` на `otel-collector`):
```bash
istioctl install --set profile=default \
  --set values.pilot.nodeSelector.role=infra \
  --set values.gateways.istio-ingressgateway.nodeSelector.role=infra \
  --set meshConfig.enableTracing=true \
  --set "meshConfig.defaultConfig.tracing.zipkin.address=jaeger-collector.istio-system.svc.cluster.local:9411" -y
```
А в `Deployment` `llm-gateway-api` передай переменную окружения:
`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector.monitoring.svc.cluster.local:4317`.

- **Почему именно так:** `OpenTelemetry Collector` служит буфером/маршрутизатором (принимает OTLP от приложений и умеет фильтровать/сэмплировать спаны до отправки в Jaeger), а Istio дорисовывает сетевые хопы `istio-ingressgateway → llm-gateway-api → llama-cpu`.
- **Как аргументировать:** полная сквозная трассировка (Distributed Tracing) + связка с логами (`Loki`) и метриками (`Prometheus`) снимает «слепые зоны» — при деградации ответа за секунды видно, тормозит сеть/Istio, FastAPI-код или сам инференс LLM.

---

## Чек-лист финальной приёмки полигона (когда проект можно считать сданным)
1. **Кластер:** `kubectl get nodes` — все 3 ноды `Ready`, поды мониторинга/GitOps строго на `k8s-infra-01`, LLM-поды на `k8s-worker-01` с `2/2` (`istio-proxy`).
2. **Сеть и ИБ:** `nftables` закрывает лишние порты хостов; `PeerAuthentication STRICT` + `AuthorizationPolicy` блокируют неавторизованный доступ к `llama-cpu`.
3. **GitOps:** коммит изменения `APP_VERSION=v2` в GitLab → сборка в GitLab Runner → автообновление в кластере через ArgoCD.
4. **Mesh:** в **Kiali** виден живой граф трафика `90/10` и значок замка mTLS.
5. **Observability:** один `POST /translate` через IP `istio-ingressgateway` оставляет: метрику в **Prometheus**, JSON-лог с `trace_id` в **Loki/Grafana** и полный waterfall-трейс `Ingress → FastAPI → llama-cpu` в **Jaeger**.
6. **Chaos-тест:** при выключении `k8s-worker-01` `Prometheus`, `Grafana`, `Alertmanager`, `Loki`, `Jaeger` и `ArgoCD` на `k8s-infra-01` **не падают**, фиксируют алерт и сохраняют историю до момента отказа.

---

## Шпаргалка диагностики: как самому понимать, что пошло не так

Когда что-то зависает (а на первом проекте это нормально), **не гадай — проверяй по 4 командам снизу вверх**:

1. **Проблема на уровне ноды / `kubeadm` / `containerd`:**
   ```bash
   sudo systemctl status kubelet containerd
   sudo journalctl -u kubelet -n 50 --no-pager   # Главная команда: здесь написана точная причина, почему нода NotReady
   sudo crictl ps -a                             # Какие контейнеры запущены или упали на этой ноде до старта API
   ```
2. **Под завис в `Pending`:**
   ```bash
   kubectl -n <ns> describe pod <имя_пода>       # Смотри блок Events в самом низу!
   ```
   - `0/3 nodes are available: node(s) didn't match Pod's node affinity` → забыл `kubectl label node ... role=infra` (или `role=app`).
   - `unbound immediate PersistentVolumeClaims` → не установлен `local-path-provisioner` или он не помечен как `default`.
   - `Insufficient cpu / memory` → выдели ВМ больше RAM/vCPU или уменьши `resources.requests`.
3. **Под в `CrashLoopBackOff` или `ImagePullBackOff`:**
   ```bash
   kubectl -n <ns> logs <имя_пода> --previous    # Логи упавшего контейнера (если в Istio — добавь `-c api`)
   ```
   - `http: server gave HTTP response to HTTPS client` → на одной из K8s-нод забыл положить `hosts.toml` в `/etc/containerd/certs.d/192.168.92.60:5050/` (или не перезапустил `containerd`).
   - `SystemdCgroup` рассинхрон → проверь `grep SystemdCgroup /etc/containerd/config.toml` (должно быть `true`).
4. **Сервис работает, но снаружи нет ответа или рвётся Istio/Jaeger:**
   - Проверь в `Service` имя порта (`name: http`, иначе Istio считает его сырым TCP).
   - Убедись, что Envoy и Python используют **один формат заголовка трассировки** — Istio 1.24 по умолчанию понимает W3C `traceparent`, который как раз и шлёт `HTTPXClientInstrumentor` из Python.
   - Проверь `kubectl -n <ns> get svc` — если у `LoadBalancer` вместо IP висит `<pending>`, проверь логи подов `metallb-system` и диапазон `192.168.92.80-192.168.92.89`.
