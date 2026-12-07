# Журнал прогресса пилота (`pilot`) и разбор реальных ошибок (Troubleshooting Log)

> Документ фиксирует фактический ход развёртывания локального **пилотного прототипа будущего продакшена** (VMware Workstation + Ubuntu 26.04.1 LTS + `kubeadm` v1.36 + DevOps/Observability), все встреченные ошибки, их первопричины и проверенные решения. Материал полностью очищен от закрытых данных и может напрямую использоваться при публикации пошагового open-source прототипа в Git и написании статьи для Habr.

**Последнее обновление:** 2026-12-07  
**Текущий этап:** **Этап 5 (GitLab + Registry + Runner + ArgoCD) развёрнут, код `llm-gateway` запушен в GitLab**; осталось подключить `argocd-app.yaml` и проверить автовыкатку, затем переходим к **Этапу 6** (`Istio + Kiali`).

---

## 1. Статус узлов пилота

### Сводная таблица

| Узел / Образ | IP (`VMnet8`) | Интерфейс | Выделение на старте → Боевой экономный профиль | Статус | Что уже сделано |
|---|---|---|---|---|---|
| `ubuntu-26.04-base` | DHCP (эталон) | `ens160` | `2 vCPU / 4 GB` | **Готов (`base-clean`)** | Установлена Ubuntu 26.04.1 LTS Server (minimized), OpenSSH, снят снапшот `base-clean`. |
| **`mgmt-01`** | `192.168.92.10` | `ens160` | `2 vCPU / 2 GB` → `1–2 vCPU / 2 GB` | **Готова (Этапы 0–5)** | `terraform 1.17.3` (backend S3 + `use_lockfile`), `ansible 13.1.0`, `kubectl 1.36.7`, `helm v4.3.0`. Код `llm-gateway` запушен в GitLab. |
| **`k8s-cp-01`** | `192.168.92.21` | `ens160` | `2 vCPU / 4 GB` → `2 vCPU / 4 GB` | **Ready (Control Plane `v1.36.7`)** | `kubeadm init`, `etcd`, `apiserver`, `CoreDNS`, `Calico`, `MetalLB`, `containerd certs.d`. |
| **`k8s-infra-01`** | `192.168.92.31` | `ens160` | `4 vCPU / 8–10 GB` | **Ready (`role=infra`, Этапы 0–5)** | S3 `pgsty/silo` (`.85`), `Prometheus` + `Grafana` (`.81`) + `Alertmanager`, **`ArgoCD`** (`.82`), `containerd certs.d`. |
| **`k8s-worker-01`** | `192.168.92.50` | `ens160` | `4 vCPU / 8 GB` | **Ready (`role=app`, Этапы 0–5)** | Запущена CPU LLM **`llama-cpu`** (`Qwen2.5-0.5B-Instruct`, `~110 tok/s`) из S3, `containerd certs.d`. |
| **`devops-01`** | `192.168.92.60` | `ens160` | `4 vCPU / 8 GB` | **Готова (Этап 5)** | `Docker 29.1.3`, **GitLab CE `17.8.1`** (`:80`), **Container Registry** (`:5050`), **GitLab Runner `19.6.2`** (`docker` executor). |

### Карта следующих этапов

- [x] **Этап 0:** Базовая ВМ `ubuntu-26.04-base` и первичная настройка 5 ВМ (`.10`, `.21`, `.31`, `.50`, `.60`)
- [x] **Этап 1:** `bootstrap-mgmt.sh`, `Terraform` (`yamlencode`) и `Ansible` под **`v1.36.7`** на все 5 ВМ (`failed=0`)
- [x] **Этап 2:** Кластер **`kubeadm` `v1.36.7`**, **`Calico v3.33.1`**, `local-path`, `MetalLB` (`.80–.89`), S3 **`pgsty/silo`** (`.85`) и миграция `tfstate` в S3 (`use_lockfile = true`)
- [x] **Этап 3:** `Prometheus + Grafana + Alertmanager` (`kube-prometheus-stack-94.5.0`) на `k8s-infra-01` (`192.168.92.81`)
- [x] **Этап 4:** CPU LLM `llama-cpu` из S3 + создан DevSecOps-проект [`pilot/llm-gateway/`](../llm-gateway/app.py) (`FastAPI`, `pytest`, `ruff`, `bandit`, `Kaniko`, `Trivy`, `ArgoCD`)
- [x] **Этап 5a:** `GitLab CE` + `Registry` + `Runner` на `devops-01`, `containerd 2.2.2 certs.d` на нодах, `ArgoCD` (`192.168.92.82`) на `k8s-infra-01`, первый `git push` в GitLab
- [ ] **Этап 5b:** Применить `argocd-app.yaml` и проверить зелёный CI/CD + автодеплой `llm-gateway-api` в кластер
- [ ] **Этап 6:** `Istio Service Mesh` (`mTLS STRICT`, Canary `90/10`) + `Kiali`
- [ ] **Этап 7:** `Loki + OpenTelemetry + Jaeger` + chaos-тест выключением `k8s-worker-01`

---

## 2. История ошибок («грабли») и их точные решения

Ниже собраны все проблемы, с которыми столкнулись от старта стенда до полной настройки `mgmt-01`.

### Ошибка 1. Запрет запуска PowerShell-скриптов на Windows
- **Симптом:** при попытке запустить `.ps1`-скрипт создания ВМ Windows возвращает ошибку о запрете выполнения сценариев (`ExecutionPolicy`).
- **Причина:** политика выполнения скриптов по умолчанию (`Restricted`) блокирует локальные `.ps1` файлы.
- **Решение:** запускать с явным обходом политики только для текущего процесса:
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\deploy\pilot\vmware\new_base_vm.ps1
  ```

### Ошибка 2. Совместимость VMware Workstation с WSL2 / Hyper-V
- **Причина:** на хосте Windows с активными `WSL2` / `Windows Hypervisor Platform` включённая в `.vmx` вложенная виртуализация конфликтует с хостовым гипервизором.
- **Решение:** в `.vmx` базовой ВМ и всех клонов принудительно выставлено:
  ```text
  vhv.enable = "FALSE"
  ```

### Ошибка 3. Побочные хоткеи и перехват экрана при работе через RDP
- **Наблюдение:** во время установки ОС в окне VMware поверх удалённого рабочего стола (RDP) возможны перехваты комбинаций клавиш на уровне хоста/RDP-сессии (в т. ч. срабатывание снимков экрана).
- **Рекомендация:** как только включён `OpenSSH server`, переносить всю дальнейшую работу с консолью из графического окна VMware в обычную SSH-сессию с хоста.

### Ошибка 4. Выбор состояния в мастере клонирования VMware (`Clone Source`)
- **Ситуация:** по умолчанию мастер предлагает `The current state in the virtual machine`, что создаёт лишний промежуточный снапшот при каждом linked clone.
- **Решение:** выбирать **`An existing snapshot (powered off only): base-clean`** и тип **`Create a linked clone`** (или создавать сразу все 5 ВМ через [`create_lab_vms.ps1`](../vmware/create_lab_vms.ps1)).
- **Стратегия экономии ресурсов:** на старте клонировать все ВМ с минимальными `2 vCPU / 4 GB` (для `mgmt-01` — `2 GB`), настраивать сеть по очереди и увеличивать память тяжёлым узлам (`k8s-infra-01`, `k8s-worker-01`, `devops-01`) только на этапах установки тяжёлых сервисов.

### Ошибка 5. Консоль ВМ «замерла»: курсор мигает, текст не вводится (`Ctrl+S` / `Ctrl+Q`)
- **Симптом:** после закрытия `Virtual Machine Settings` курсор в приглашении Ubuntu TTY мигает, но нажатия клавиш не отображаются.
- **Причина:** в Linux-терминале случайное нажатие **`Ctrl + S`** включает программную блокировку потока вывода `XOFF`. (Также в консоли VMware важно проверять английскую раскладку `ENG` на хосте и клик фокусом внутрь окна ВМ.)
- **Решение:** нажать **`Ctrl + Q`** (сигнал `XON` снимает блокировку) и `Enter` — сработало мгновенно.

### Ошибка 6. После клонирования интерфейс `ens160` лежит (`DOWN`) и не получает IP
- **Симптом:** на первом запуске клона команда `ip -br a` показала `ens160 DOWN` без IPv4-адреса.
- **Первопричина:** при установке `ubuntu-26.04-base` установщик `subiquity` создал файл `/etc/netplan/00-installer-config.yaml` с жёсткой привязкой к MAC-адресу базовой ВМ:
  ```yaml
  match:
    macaddress: 00:0c:29:6d:44:31
  set-name: ens160
  ```
  При клонировании VMware выдал клону новый MAC-адрес (`00:0c:29:96:94:30`). `systemd-networkd` не нашёл интерфейс со старым MAC, поэтому не поднял порт и не отправил DHCP-запрос.
- **Быстрый подъём сети в ОЗУ (чтобы сразу зайти по SSH и не набирать YAML руками в консоли):**
  ```bash
  sudo ip addr add 192.168.92.10/24 dev ens160 && sudo ip link set ens160 up && sudo ip route add default via 192.168.92.2
  ```
- **Важный нюанс про шлюз `192.168.92.2`:** в VMware NAT (`VMnet8`) адрес `.1` (`192.168.92.1`) принадлежит виртуальному адаптеру самой Windows для связи с гостями, а **`192.168.92.2`** — это служба **VMware NAT Service** (маршрутизатор в интернет и локальный DNS-прокси).

### Ошибка 7. `Cannot find unique matching interface for ens160` при `sudo netplan apply`
- **Симптом:** после записи нового `/etc/netplan/50-lab-static.yaml` команда `sudo netplan apply` выдала ошибку `Cannot find unique matching interface for ens160`.
- **Первопричина:** `netplan` объединяет **все** `*.yaml`-файлы в каталоге `/etc/netplan/`. Внутри `/etc/netplan/` остался старый `00-installer-config.yaml`, и при слиянии к нашему `50-lab-static.yaml` приклеилось устаревшее условие `match: macaddress: 00:0c:29:6d:44:31`.
- **Решение:** убрать все старые конфиги из `/etc/netplan/` в бэкап и переприменить `netplan`:
  ```bash
  sudo mkdir -p /root/netplan-backup
  sudo mv /etc/netplan/00-installer-config.yaml /root/netplan-backup/
  sudo netplan apply
  ```
- **Дополнительная защита:** в дальнейшем на клонах лучше также отключать перегенерацию сети со стороны `cloud-init`:
  ```bash
  echo 'network: {config: disabled}' | sudo tee /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg
  ```

### Ошибка 8. `-bash: ping: command not found` и `Package 'ping' has no installation candidate`
- **Симптом:** в `Ubuntu Server (minimized)` команда `ping` отсутствует, а `apt install ping` завершается `Error: Package 'ping' has no installation candidate`.
- **Причина:** утилита `ping` находится в пакете **`iputils-ping`**.
- **Решение:** для быстрой проверки использовать `curl -I https://8.8.8.8` / `getent hosts ya.ru`, либо поставить:
  ```bash
  sudo apt-get install -y iputils-ping
  ```

### Ошибка 9. Интернет по IP (`8.8.8.8`) уже есть, но `ya.ru` / `apt-get` не резолвятся до `netplan apply`
- **Симптом (на `k8s-cp-01`):** `curl -I https://8.8.8.8` отвечает `HTTP/2 302`, а `curl -I https://ya.ru` выдаёт `Could not resolve host: ya.ru`.
- **Причина:** временная связка `ip addr add ... && ip link set ... up && ip route add default ...` настраивает IP и шлюз, но **не задаёт DNS-серверы** в `systemd-resolved`.
- **Решение:** запускать `apt-get update && apt-get install ...` **строго после** `sudo netplan apply` (где прописаны `nameservers: [192.168.92.2, 8.8.8.8]`).

### Ошибка 10. Опечатки при ручном вводе в консоли и `Network error` на старте SSH
- **На `k8s-cp-01`:** опечатка `ip link set ens160 ip` вместо `up` даёт `Error: either "dev" is duplicate, or "ip" is garbage`. Так как `ip addr add` из первой части уже сработал, продолжать нужно с `sudo ip link set ens160 up && sudo ip route add default via 192.168.92.2`.
- Если при подключении с Windows появляется `Network error...` — проверять, что подключение идёт именно из **Windows PowerShell** (`ssh opsadmin@192.168.92.X`), а не из WSL2 (где подсеть VMware может не маршрутизироваться), и что интерфейс уже в статусе `UP`.

### Ошибка 11. Сбитые отступы YAML в `group_vars/all.yml` при генерации через Terraform heredoc (`<<-EOT`)
- **Симптом (Этап 1, `terraform apply`):** в выводе `local_file.ansible_group_vars` у `cluster_nodes` строка `- name:` получила 6 пробелов отступа, а `ip:` и `role:` — по 4 пробела (`      - name:` перед `    ip:`), а в `inventory.ini` накопились лишние отступы из-за `%{for ...~}` / `%{if ...~}`.
- **Причина:** модификатор `~}` в heredoc `<<-EOT` убирает перевод строки, склеивая лидирующие пробелы вложенных директив, из-за чего сгенерированный YAML стал невалидным для Ansible.
- **Решение:** в [`scope1-iac/terraform/main.tf`](../scope1-iac/terraform/main.tf) `group_vars/all.yml` переведён на встроенную функцию **`yamlencode(...)`** (гарантирует валидный YAML), а `inventory.ini` — на `join("\n", flatten([...]))` без heredoc-отступов.

### Ошибка 12. Ansible игнорирует `ansible.cfg` и `inventory.ini` (`world writable directory`)
- **Симптом (Этап 1, `ansible all -m ping`):** `[WARNING]: Ansible is being run in a world writable directory (.../scope1-iac/ansible), ignoring it as an ansible.cfg source.` и `No inventory was parsed`.
- **Причина:** при копировании через `scp -r` с Windows (NTFS) каталоги получили права `0777` (запись разрешена всем — *world-writable*). Ansible из соображений безопасности отказывается читать `ansible.cfg` из такой папки, а без него не видит `inventory = ./inventory.ini` и `host_key_checking = False`.
- **Решение:** убрать права записи для группы и остальных пользователей на весь каталог:
  ```bash
  chmod -R go-w ~/scope1-iac
  ```

### Ошибка 13. `curl: (56) OpenSSL SSL_read ... unexpected eof` при установке Helm через `get.helm.sh`
- **Симптом (`bootstrap-mgmt.sh`):** скачивание архива с `get.helm.sh` через VMware NAT обрывается на `OpenSSL/3.5.5` (`unexpected eof while reading`), в том числе с `--http1.1 --retry 5`.
- **Решение:** переключение на **официальный `apt`-репозиторий Helm** (`packages.buildkite.com/helm-linux/helm-debian/any/`), который установил `helm v4.3.0` (`KubeClientVersion: v1.37`). В [`bootstrap-mgmt.sh`](../scope1-iac/bootstrap-mgmt.sh) способ установки также обновлён на `apt`.

### Ошибка 14. `no matches for kind "Installation" in version "operator.tigera.io/v1"` при установке Calico v3.33.1
- **Симптом (Этап 2, установка Calico):** `tigera-operator.yaml` применился, а `custom-resources.yaml` упал с ошибкой `ensure CRDs are installed first` (`Installation`, `APIServer`, `Goldmane`, `Whisker`).
- **Причина:** в **Calico v3.33** (в отличие от более старых версий вроде v3.29) CRD-ресурсы оператора вынесены в отдельный манифест **`operator-crds.yaml`**.
- **Решение:** предварительно установить `operator-crds.yaml` (через `kubectl create -f`), а затем уже применять `custom-resources.yaml`. В [`KUBEADM_ISTIO_FULL_ROADMAP.md`](../exercises/KUBEADM_ISTIO_FULL_ROADMAP.md) команда обновлена.

### Ошибка 15. `ErrImagePull` на образе `minio/minio:...` при подъёме S3-хранилища
- **Симптом (Этап 2, namespace `storage`):** `minio-pvc` привязался (`Bound`), MetalLB выдал IP `192.168.92.85`, но под завис в `ErrImagePull`.
- **Причина:** официальные образы `minio/minio` были удалены с Docker Hub (`404 Not Found`), а `quay.io/minio/minio` требует авторизацию (`401`).
- **Решение:** замена образа на поддерживаемый open-source форк **`pgsty/silo:RELEASE.2026-12-07T07-00-00Z`** (100% совместим по переменным `MINIO_ROOT_USER`/`MINIO_ROOT_PASSWORD`, аргументам `server /data --console-address :9001` и S3 API). Образ обновлён в [`KUBEADM_ISTIO_FULL_ROADMAP.md`](../exercises/KUBEADM_ISTIO_FULL_ROADMAP.md).

### Ошибка 16. Таймаут при `helm repo add` (`prometheus-community`, `argo-helm` — `context deadline exceeded`)
- **Симптом (Этапы 3 и 5):** `helm repo add` на `*.github.io` падает с `context deadline exceeded` (слишком большой `index.yaml` или Go-клиент `helm` в ВМ застревает на IPv6/TLS через VMware NAT).
- **Решение:** скачивание напрямую компактного `.tgz`-архива нужного релиза с GitHub Releases через `curl -4 -fL --http1.1 --retry 5` (`kube-prometheus-stack-94.5.0.tgz`, `argo-cd-10.20.4.tgz`) и установка локально из `/tmp/*.tgz`. Обновлено в [`KUBEADM_ISTIO_FULL_ROADMAP.md`](../exercises/KUBEADM_ISTIO_FULL_ROADMAP.md).

### Ошибка 17. Зависание `initContainer` на скачивании GGUF с HuggingFace (`1116` байт редиректа)
- **Симптом (Этап 4.1, `llama-cpu`):** `fetch-model` завис на `Init:0/1`, показав только `1116` байт (тело ответа `302 Redirect` на `us.aws.cdn.hf.co`), в то время как с Windows файл качается на `~21 MB/s`.
- **Причина:** большие TLS-потоки к внешнему CDN через оверлей Calico + VMware NAT залипают, плюс в реальном продакшене веса моделей не скачивают из интернета на каждый под.
- **Решение:** корпоративный паттерн **Model Registry в S3** — скачивание весов на хосте и публикация в бакет `models` нашего локального `pgsty/silo` (`http://minio-s3.storage.svc.cluster.local:9000/models/qwen2.5-0.5b.gguf`) с проверкой минимального размера файла (`wc -c`).

### Ошибка 18. В `containerd 2.2.2` (Ubuntu 26.04) `config_path = ''` пустой по умолчанию
- **Суть (Этап 5, подключение локального HTTP Registry):** подтверждено на всех 3 нодах — в `/etc/containerd/config.toml` обе секции (`[plugins.'io.containerd.cri.v1.images'.registry]` на строке 54 и `[plugins.'io.containerd.transfer.v1.local']` на строке 245) имеют `config_path = ''`. Без заполнения `config_path = '/etc/containerd/certs.d'` любые файлы `hosts.toml` игнорируются, а `kubelet` падает с `ErrImagePull`.
- **Решение:** прописано `config_path = '/etc/containerd/certs.d'` через Ansible на всех нодах, создан `/etc/containerd/certs.d/192.168.92.60:5050/hosts.toml`, `containerd` перезапущен.

### Ошибка 19. `-bash: newgrp: command not found` и `docker.sock: permission denied` на `Ubuntu Server (minimized)`
- **Симптом (Этап 5, `devops-01`):** после `sudo usermod -aG docker opsadmin` вызов `newgrp docker` завершается `command not found`, а `docker compose up -d` получает `permission denied` к `/var/run/docker.sock`.
- **Причина:** в минимальном образе Ubuntu Server нет утилиты `newgrp`, а новая группа применяется только при новой login/SSH-сессии.
- **Решение:** запускать через `sudo docker ...` в текущей сессии или переподключиться по SSH.

### Уточнение по безопасности: `sudo chmod 440 /etc/sudoers.d/90-opsadmin`
- Это права доступа **на сам файл конфигурации** на диске (`r--r-----` для `root:root`), а не права пользователя в системе.
- Сами полномочия пользователя `opsadmin` задаёт содержимое файла (`opsadmin ALL=(ALL) NOPASSWD:ALL`), а `chmod 440` нужен потому, что утилита `sudo` из соображений безопасности отказывается читать drop-in файлы в `/etc/sudoers.d/`, если у них права мягче `0440`/`0400`.

---

## 3. Исправленная шпаргалка Этапа 0 для оставшихся 3 клонов

Учитывает все найденные нюансы (`ens160`, удаление `00-installer-config.yaml`, отключение сетевого `cloud-init`, `IFACE` через `ip -br link`, запуск `apt-get` после `netplan apply`).

### Адреса оставшихся ВМ
- `k8s-infra-01` → `192.168.92.31`
- `k8s-worker-01` → `192.168.92.50`
- `devops-01` → `192.168.92.60`

### Шаг А. В консоли VMware (поднять сеть на время сессии)
*(Если терминал не печатает — нажми `Ctrl+Q` и проверь раскладку `ENG`. Внимательно: `ens160 up`, не `ip`!)*
```bash
# Подставь .31 / .50 / .60 вместо X:
sudo ip addr add 192.168.92.X/24 dev ens160 && sudo ip link set ens160 up && sudo ip route add default via 192.168.92.2
```

### Шаг Б. По SSH с Windows PowerShell (`ssh opsadmin@192.168.92.X`)

1. Задать переменные текущего узла (пример для `k8s-infra-01`):
```bash
VM_NAME="k8s-infra-01"
VM_IP="192.168.92.31"
```

2. Выполнить единый исправленный блок:
```bash
sudo hostnamectl set-hostname "$VM_NAME"
sudo rm -f /etc/machine-id /var/lib/dbus/machine-id
sudo systemd-machine-id-setup
sudo rm -f /etc/ssh/ssh_host_*
sudo dpkg-reconfigure -f noninteractive openssh-server

echo "opsadmin ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/90-opsadmin
sudo chmod 440 /etc/sudoers.d/90-opsadmin

grep -q "mgmt-01" /etc/hosts || cat <<'EOF' | sudo tee -a /etc/hosts
192.168.92.10 mgmt-01
192.168.92.21 k8s-cp-01
192.168.92.31 k8s-infra-01
192.168.92.50 k8s-worker-01
192.168.92.60 devops-01
EOF

IFACE=$(ip -br link | awk '$1 != "lo" {print $1; exit}')
sudo mkdir -p /root/netplan-backup
sudo mv /etc/netplan/*.yaml /root/netplan-backup/ 2>/dev/null || true
sudo mkdir -p /etc/cloud/cloud.cfg.d
echo 'network: {config: disabled}' | sudo tee /etc/cloud/cloud.cfg.d/99-disable-network-config.cfg

cat <<EOF | sudo tee /etc/netplan/50-lab-static.yaml
network:
  version: 2
  ethernets:
    ${IFACE}:
      dhcp4: false
      addresses:
        - ${VM_IP}/24
      routes:
        - to: default
          via: 192.168.92.2
      nameservers:
        addresses: [192.168.92.2, 8.8.8.8]
EOF
sudo chmod 600 /etc/netplan/50-lab-static.yaml
sudo netplan apply

sudo apt-get update && sudo apt-get install -y open-vm-tools iputils-ping
```

3. Контрольная проверка и перезагрузка перед переходом к следующему клону:
```bash
hostname && ls /etc/netplan/ && ip -br a && ping -c 2 ya.ru
sudo reboot
```
После перезагрузки убедиться, что `ssh opsadmin@192.168.92.X` входит уже с новым приглашением `opsadmin@<VM_NAME>`, и выключить ВМ (`sudo poweroff`).
