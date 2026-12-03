# Talos + Kubernetes upgrade runbook: Talos 1.8.3 → 1.14.7, k8s 1.33.0 → 1.37 (both clusters)

Written 2026-12-03 from the live clusters and the Talos source at each release tag.

## Overall order: Talos first, then Kubernetes

Change one kind of thing at a time. Talos 1.14 still accepts Kubernetes 1.33, so there's no
need to interleave the two:

| # | Step | Reboots? | Status |
|---|---|---|---|
| 1 | Talos → **1.10.9** on all 7 nodes | yes, one node at a time | ✅ all 7 nodes done 2026-12-03 (~2 min/node, ~1 h total incl. checks) |
| 2 | k8s 1.33.0 → **1.33.13** patch, both clusters ([below](#step-2-kubernetes-13313-patch)) | no | ✅ both clusters 2026-12-03 |
| 3 | Talos → **1.12.12** on all 7 nodes | yes | ✅ all 7 nodes 2026-12-03 (etcd now 3.6.14) |
| 4 | Talos → **1.14.7** on all 7 nodes | yes | ✅ all 7 nodes 2026-12-03 (etcd 3.7.4, kernel 6.18.65; Talos API now negotiates X25519MLKEM768) |
| 5 | Cilium 1.17.2 → whatever k8s 1.37 needs ([below](#steps-5-6-cilium-then-kubernetes-minors)) | no (rolling DaemonSet) | not yet planned |
| 6 | k8s 1.34 → 1.35 → 1.36 → 1.37, one minor at a time | no | not yet planned |

Step 2 is the security win: 1.33.0 is the original April 2025 release, and 1.33.13
(2026-06-12) was the last patch before 1.33 reached end-of-life. It needs nothing but Talos
≥ 1.10 underneath, so do it as soon as step 1 is finished.

## Why

- Both clusters run Talos **1.8.3** with Kubernetes **1.33.0**. Talos 1.8 was never
  validated with 1.33, so this pairing is unsupported today.
- Kubernetes 1.33.0 has none of the 13 patch releases, and 1.33 is end-of-life (last patch
  2026-06-12). 1.34 stopped getting patches around 2026-10; 1.35–1.37 are supported.
- Kernel 6.6.60 has the `memory.stat` bug that turns `kubectl top node` into `<unknown>`.
- Post-quantum TLS: Talos 1.8 is built with Go 1.22, so apid (:50000) only does classical
  key exchange. Talos 1.10+ is built with Go 1.24+, which adds hybrid ML-KEM.

## The path: three hops, not six

Each Talos release declares the oldest version it can upgrade from and the Kubernetes range
it accepts (`pkg/machinery/compatibility/talos1XX/*.go` at each tag):

| Target | Upgrades from | Kubernetes range | Kernel | etcd | Go |
|---|---|---|---|---|---|
| 1.9.6 | ≥ 1.8.0 | 1.27 – **1.32** ✗ | 6.12 | 3.5 | 1.23 |
| **1.10.9** | ≥ 1.8.0 | 1.28 – 1.33 ✓ | 6.12 | 3.5.2x | 1.24 |
| 1.11.6 | ≥ 1.9.0 | 1.29 – 1.34 | 6.12 | 3.6 | 1.24 |
| **1.12.12** | ≥ 1.10.0 | 1.30 – 1.35 ✓ | 6.18 | 3.6 | 1.25 |
| 1.13.13 | ≥ 1.11.0 | 1.31 – 1.36 | 6.18 | 3.6 | 1.26 |
| **1.14.7** | ≥ 1.12.0 | 1.32 – 1.37 ✓ | 6.18 | 3.7 | 1.26 |

**1.8.3 → 1.10.9 → 1.12.12 → 1.14.7.** Skip 1.9 because it rejects Kubernetes 1.33.
The order also takes etcd through the required steps: 3.5.2x (1.10), then 3.6 (1.12), then
3.7 (1.14 runs etcd 3.6+ only). Nothing pins `cluster.etcd.image`, so etcd follows Talos.

Seven nodes × three hops = **21 node upgrades**, about 5–10 minutes each. Plan one hop per
evening, cilium first and mesh after it.

## Fixed facts

| | |
|---|---|
| Image Factory schematic | `ce4c980550dd2ab1b17bbf2b08801c7eb59418eafe8f279833297925d67c7515` = `siderolabs/qemu-guest-agent` only |
| Installer | `factory.talos.dev/installer/ce4c9805…7515:<version>`. 200 OK verified for v1.10.9, v1.12.12, v1.14.7 |
| Boot | SeaBIOS + GRUB (`BOOT_IMAGE=/A/vmlinuz`). 1.10+ keeps GRUB on upgrade; 1.12 sets `grubUseUKICmdline=false` on upgraded nodes. No action needed. |
| talos-cilium | cilium-1 `.3.20` (VM 8001, prox01) · cilium-2 `.3.22` (8002, prox02) · cilium-3 `.3.24` (8003, prox03) · cilium-4 `.3.26` (8004, prox04). 4 etcd members, so it survives 1 down. |
| talos-mesh | mesh-1 `.5.20` (9001, prox01) · mesh-2 `.5.22` (9002, prox02) · mesh-3 `.5.24` (9003, prox04). 3 etcd members, so it survives 1 down. |

> ⚠️ **Never upgrade without `--image factory.talos.dev/…`.** Both live configs still say
> `machine.install.image: ghcr.io/siderolabs/installer:v1.10.1`, the plain image *without*
> qemu-guest-agent. Using it would silently drop the agent, which breaks `qm shutdown` and
> the resize procedure. As of 1.14, `ghcr.io/siderolabs/installer` is no longer published at all.

## Release-note changes checked against this setup

| Version | Change | Effect here |
|---|---|---|
| 1.9 | i915/amdgpu moved to extensions; `talosctl disks` removed | none (hop skipped anyway) |
| 1.10 | cgroups v1 removed | none (already v2) |
| 1.10 | `.machine.install.extensions` ignored | none: extensions come from the factory schematic |
| 1.10 | kernel args live in the UKI on fresh UEFI installs | none: BIOS/GRUB, existing install |
| 1.10 | unified `/usr` rootfs; extensions must follow | qemu-guest-agent from the factory is built per version ✓ |
| 1.11 | image refs in config must carry a tag | ours do (`kube-apiserver:v1.33.0` …) ✓ |
| 1.12 | etcd image from `registry.k8s.io/etcd` | registry discovery is disabled, but image pulls are not; just make sure the nodes can reach registry.k8s.io |
| 1.12 | apiserver uses CIS cipher-suite defaults | TLS 1.3 clients unaffected; old TLS 1.2 tooling could fail (unlikely) |
| 1.12 | `.machine.network` / `.machine.registries` deprecated | still supported; migrate later |
| 1.13 | upgrades go through `LifecycleService` | use talosctl ≥ 1.12 for the 1.12→1.14 hop (see step 0) |
| 1.14 | etcd `/metrics` + `/health` move from 2379 to **2383** | the mesh kube-prometheus-stack has `kubeEtcd: true`, but no `etcd_*` series are scraped today, so nothing breaks; fix the target if you ever want etcd metrics |
| 1.14 | in-tree volume plugins deprecated (kubelet sandbox) | none: all storage is CSI (ceph-csi, smb) |
| 1.14 | workload isolation / `FilesystemTrimConfig` are opt-in docs | upgraded nodes keep the old behavior |
| 1.14 | `send_redirects=0` by default | vpn-gateway routes via its macvlan default route, not ICMP redirects; still confirm egress after cilium nodes |
| 1.14 | `apply-config --mode=reboot` removed | update any muscle memory |

## Step 0: once, before the first hop

1. **Get matching talosctl binaries** (local client is 1.10.1):
   ```sh
   mkdir -p ~/bin
   for v in 1.10.9 1.12.12 1.14.7; do
     curl -fsSL -o ~/bin/talosctl-$v \
       https://github.com/siderolabs/talos/releases/download/v$v/talosctl-linux-amd64
     chmod +x ~/bin/talosctl-$v
   done
   ```
   For each hop, run the upgrade with the **target** version's client, except **1.12 → 1.14**:
   the 1.14 client defaults to the new `LifecycleService` API (it has a `--legacy` flag to force
   the old one). On 2026-12-03 that hop was run with `talosctl-1.12.12` plus the 1.14.7 factory image,
   which is the path we'd already proven against 1.12 nodes. Use the 1.14.7 client from then on.
2. **Silence Alertmanager** on talos-cilium for each node (both clusters email through it),
   or expect NodeNotReady / etcd / Vault-sealed mail. Expire the silences once the node passes its gates:
   ```sh
   AM(){ kubectl -n monitoring exec alertmanager-prom-alertmanager-0 -c alertmanager -- \
         amtool --alertmanager.url=http://localhost:9093 "$@"; }
   for m in 'node=<name>' 'instance=~<ip>.*' 'instance=<name>'; do
     AM silence add "$m" --duration=90m --author=<you> --comment="Talos upgrade <name>"; done
   AM silence add alertname=~'etcd.*|KubeNodeNotReady|KubeNodeUnreachable|TargetDown|KubeDaemonSet.*|KubePodNotReady|KubeDeploymentReplicasMismatch' \
     --duration=90m --author=<you> --comment="Talos upgrade <name> (cluster-wide side effects)"
   AM silence expire <id> ...        # when done
   ```
3. **Pre-flight check of both clusters.** It must be clean before starting:
   ```sh
   talosctl --context talos-cilium -n 192.168.3.20 health
   talosctl --context talos-mesh   -n 192.168.5.20 health
   kubectl get nodes -o custom-columns=N:.metadata.name,T:.spec.taints   # no control-plane NoSchedule
   ceph -s                                                                # on a prox host: HEALTH_OK
   ```
   Also confirm no thread is stuck in D state (csi-mount-probe `csi_dstate_task_seconds`).
   A pod stuck on a dead CIFS mount makes the graceful drain abort.

## Every hop, every node: the loop

Set per hop: `V=1.10.9` (then `1.12.12`, then `1.14.7`),
`S=ce4c980550dd2ab1b17bbf2b08801c7eb59418eafe8f279833297925d67c7515`,
`IMG=factory.talos.dev/installer/$S:v$V`, `T=~/bin/talosctl-$V`.

**Start of each hop, per cluster:** take an etcd snapshot (keep it outside the repo):
```sh
mkdir -p ~/talos-backups
$T --context talos-cilium -n 192.168.3.20 etcd snapshot ~/talos-backups/cilium-etcd-$(date +%F)-pre-$V.db
$T --context talos-mesh   -n 192.168.5.20 etcd snapshot ~/talos-backups/mesh-etcd-$(date +%F)-pre-$V.db
```

**Per node:**
```sh
$T --context <ctx> -n <ip> upgrade --image $IMG --wait      # cordons, drains, installs to the B side, reboots
```
No `--preserve` flag: talosctl 1.10+ no longer has it, and upgrades always keep EPHEMERAL (`/var`).
`--wait` is the default (30 min timeout).

**Gate before the next node.** Every item must pass:
```sh
$T --context <ctx> -n <ip> version | grep Tag                 # server = v$V
$T --context <ctx> -n <ip> get extensions                     # qemu-guest-agent present
ssh root@<prox host> qm agent <vmid> ping                     # Proxmox sees the agent
$T --context <ctx> -n <first-other-node> etcd members         # all members listed
$T --context <ctx> -n <ip> etcd status                        # this member healthy, no errors
kubectl get node <name>                                       # Ready, uncordoned
kubectl -n kube-system get pod -o wide --field-selector spec.nodeName=<name> | grep -E 'cilium|csi'
```
`talosctl health` against the whole cluster is the final check for the node.
`kube-proxy ... SKIP` in its output is expected (Cilium replaces kube-proxy).

**Storage test: first node of each hop that changes the kernel (1.10: 6.12, 1.12: 6.18).**
A drained node runs only DaemonSets, so nothing proves that krbd/CephFS work on the new kernel
until something mounts a volume. Pin a throwaway pod there:
```sh
kubectl create ns talos-upgrade-test
kubectl -n talos-upgrade-test apply -f - <<'EOF'
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: rbd}
spec: {accessModes: [ReadWriteOnce], storageClassName: ceph-rbd, resources: {requests: {storage: 1Gi}}}
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: cephfs}
spec: {accessModes: [ReadWriteMany], storageClassName: ceph-cephfs, resources: {requests: {storage: 1Gi}}}
---
apiVersion: v1
kind: Pod
metadata: {name: t}
spec:
  nodeName: <name>
  restartPolicy: Never
  containers:
  - name: t
    image: busybox:1.38.0
    command: [sh, -c, 'for d in /rbd /fs; do dd if=/dev/urandom of=$d/f bs=1M count=64 conv=fsync && md5sum $d/f || exit 1; done']
    volumeMounts: [{name: rbd, mountPath: /rbd}, {name: fs, mountPath: /fs}]
  volumes:
  - {name: rbd, persistentVolumeClaim: {claimName: rbd}}
  - {name: fs, persistentVolumeClaim: {claimName: cephfs}}
EOF
kubectl -n talos-upgrade-test wait --for=jsonpath='{.status.phase}'=Succeeded pod/t --timeout=180s
kubectl -n talos-upgrade-test logs t           # two md5 lines = both wrote and fsynced
kubectl delete ns talos-upgrade-test           # PVs are Delete-policy, so they go too
```
The pod runs as root on purpose: CephFS CSI volume roots are `root:root 755`, and the driver
ignores `fsGroup`, so a non-root test fails with `Permission denied`, which is a false alarm.
The PodSecurity "restricted" warning it prints is expected.

**If the node doesn't come back healthy:** `talosctl -n <ip> rollback` boots the previous
partition (A/B). It works until the next upgrade of that node overwrites the other side. A
node that fails to boot the new image falls back on its own.

## talos-cilium order: 4 → 3 → 2 → 1

| Node | Watch for |
|---|---|
| cilium-4 `.3.26` | Hosts **vpn-gateway** and argocd-server today. After the hop, run the Multus check below. Let it soak **a day** on the first hop (new kernel + krbd/CephFS + Cilium 1.17.2) before doing the rest. |
| cilium-3 `.3.24` | csi-rbdplugin may crash-loop ~2 min (`10.96.0.1:443 i/o timeout`) until the Cilium agent is ready; this is normal. |
| cilium-2 `.3.22` | none |
| cilium-1 `.3.20` | Hosted **spacetraders-pg-1** before the first hop. |

⚠️ **spacetraders-pg-1 moves on every hop**, so check where it is *before each node*:
`kubectl -n spacetraders get pod spacetraders-pg-1 -o wide`. It's the only instance
(`instances: 1`) and its PDB allows 0 disruptions, so whichever node hosts it will hang in drain.
On the 1.12 hop it had moved to cilium-2. It was caught live by waiting for Talos's own cordon, then
deleting the pod, which gave about 50 s of downtime and needed no manual cordon.

**Moving spacetraders Postgres (on whichever node hosts it).** There's no replica to switch over to. A `delete` bypasses
the PDB (an eviction doesn't), so move the pod by hand, and accept a short DB outage (3½ min
on 2026-12-03, most of it CNPG waiting for the RBD volume to detach and reattach):
```sh
kubectl cordon talos-cilium-1
kubectl -n spacetraders delete pod spacetraders-pg-1           # CNPG recreates it on the same RBD PVC, on another node
kubectl -n spacetraders get pod spacetraders-pg-1 -o wide -w   # wait Running/Ready elsewhere
# then the normal upgrade of cilium-1, and afterwards:
kubectl uncordon talos-cilium-1
```
⚠️ **Talos keeps a cordon it didn't create.** The upgrade un-cordons only a node that it
cordoned itself. Because cilium-1 was cordoned by hand first, it comes back Ready but still
`SchedulingDisabled` until you uncordon it.
Don't use CNPG's `nodeMaintenanceWindow` live: ArgoCD self-heal is on for
`talos-cilium-spacetraders-pg` and would revert it.

**Multus check after every cilium node** (pods scheduled before multus writes its CNI config
get no `net1`):
```sh
kubectl -n vpn-gateway exec deploy/vpn-gateway -- ip -br addr | grep net1     # 192.168.3.254
kubectl -n spacetraders-erl get pod -l app=spacetraders-erl                    # Ready
```
If either lacks net1, delete the **gateway pod first**, then the erl pod.

**CPU headroom.** Requests sit at 67–93% per node, so some evicted pods stay Pending until the node
returns. That's expected; check that Pending clears after each node rejoins.

> **etcd 3.5 → 3.6 is one-way.** The 1.12 hop moves etcd to 3.6.14. Once every member runs it,
> the storage version becomes 3.6, and rolling a node back to Talos 1.10 (etcd 3.5) no longer
> works without etcd's downgrade API. The `pre-1.12.12` snapshots in `~/talos-backups/` are the fallback.

## talos-mesh order: 3 → 1 → 2

| Node | Watch for |
|---|---|
| mesh-3 `.5.24` | Hosts vault-1. |
| mesh-1 `.5.20` | Hosts vault-0 and the Bitwarden kopia jobs. |
| mesh-2 `.5.22` | Last, because **all of Bitwarden** lives here today; expect a short Bitwarden outage while it reschedules (mssql-0 moves its RBD PVC). On 2026-12-03 mssql-0 took ~3 min to be Ready on its new node; check `https://bw.dlb.im/api/alive` → 200. |

**Vault after every mesh node:** the pod on the upgraded node comes back **sealed**. The other two
keep serving, so this is not an outage, but unseal before moving on (threshold 3; pass each key
as an argument, since stdin `-` fails to parse):
```sh
KUBECONFIG=~/.kube/config-talos-mesh kubectl -n vault exec vault-N -c vault -- vault status
KUBECONFIG=~/.kube/config-talos-mesh kubectl -n vault exec vault-N -c vault -- vault operator unseal <key>   # ×3
```
That's 3 unseals per hop, 9 in total. Never store the keys anywhere.

## After each hop

Fix the config drift so a future reinstall or upgrade can't pick up the plain installer:
```sh
$T --context <ctx> -n <ip> patch mc --mode=no-reboot -p \
  '[{"op":"replace","path":"/machine/install/image","value":"factory.talos.dev/installer/'$S':v'$V'"}]'
```
Do this for all seven nodes, then make the same edit in the local, gitignored
`talos/_out/controlplane.yaml`.

## Step 2: Kubernetes 1.33.13 patch

Once **all seven nodes** run Talos 1.10.9. `upgrade-k8s` doesn't reboot anything: it rolls
kube-apiserver, kube-controller-manager and kube-scheduler one node at a time, then restarts
each kubelet, and it updates the `v1.33.0` image tags in the machine configs itself. kube-proxy
is disabled in our configs, so it gets skipped.

> ⚠️ **`upgrade-k8s` also re-applies Talos's bootstrap manifests, CoreDNS included.** On
> talos-cilium, ArgoCD owns CoreDNS (`k8s/infrastructure/coredns`, with a `hosts` block for
> `smb.local` and `vault`/`registry`/`bw.dlb.im`). The 2026-12-03 dry run showed Talos replacing
> that Corefile with its default, which would have broken SMB mounts and the Vault-backed secret stores. The fix,
> now in `talos/patches/patch.yaml` and live on all cilium nodes, is `cluster.coreDNS.disabled: true`:
> Talos stops managing CoreDNS, and nothing is deleted. After it, the dry run listed no manifest changes.
> **Always read the "processing manifest … dry run, change skipped" entries before the real run.**
> talos-mesh has no ArgoCD CoreDNS app, so there Talos's update (CoreDNS 1.11.3 → 1.12.1 + cache/ttl
> defaults) was let through on purpose.

```sh
T=~/bin/talosctl-1.10.9
$T --context talos-cilium -n 192.168.3.20 upgrade-k8s --to 1.33.13 --dry-run   # read the plan
$T --context talos-cilium -n 192.168.3.20 upgrade-k8s --to 1.33.13
kubectl get nodes                                       # all v1.33.13, Ready
# then mesh, same thing
$T --context talos-mesh   -n 192.168.5.20 upgrade-k8s --to 1.33.13 --dry-run
$T --context talos-mesh   -n 192.168.5.20 upgrade-k8s --to 1.33.13
```
Watch: the apiserver blips per node (ArgoCD and controllers reconnect on their own). Vault
is unaffected: no pod restarts, so it doesn't re-seal. Update the local kubelet/apiserver image tags in
`talos/_out/controlplane.yaml` afterwards.

## Steps 5-6: Cilium, then Kubernetes minors

**Not planned in detail yet.** Write this section before starting step 5. Known constraints:
- Kubernetes control planes can't skip minors: 1.33 → 1.34 → 1.35 → 1.36 → 1.37, each one an
  `upgrade-k8s --to 1.3X.<latest>`.
- Cilium 1.17.2 (March 2025) was released before Kubernetes 1.33, so it needs upgrading before
  the first minor jump. Check Cilium's per-release Kubernetes compatibility matrix and its
  one-minor-at-a-time upgrade rule to find the Cilium sequence. It's GitOps-managed through
  `k8s/infrastructure/cilium/values.yaml` on both clusters (clustermesh, so keep them in step).
- Before each minor: scan both clusters for removed APIs (pluto or kubent), and check the
  versions of ArgoCD, CNPG, ceph-csi, cert-manager, external-secrets, Velero, multus and the
  kube-prometheus-stack charts against the target Kubernetes version.

## Cleanup, after step 4

- Optional on 1.14: add a `FilesystemTrimConfig` document (weekly trim). It only reclaims
  local-lvm thin space if the VM disks have `discard=on` in Proxmox.
- Delete the extra talosctl binaries, keeping 1.14.7 as `talosctl`, and update the client-version
  note in TALOS.md.
