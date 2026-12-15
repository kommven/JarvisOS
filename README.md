# JarvisOS

JarvisOS is a live Linux system. Its built-in assistant is called Hearth. Hearth runs on your computer. You can write the image to a USB stick, boot it to try it, and install it to a disk when you want to keep it. Nothing here requires a paid subscription or a cloud API key. A cloud model is available only if you turn it on and bring your own key.

Hearth is a local helper: a chat window on the machine, optional speech, and tools for files, packages, Wi-Fi, volume, reminders, and small saved skills. This project is not affiliated with any trademark holder.

## Make a USB stick from GitHub

Rufus writes an `.iso` file. It does not write a git checkout. The ISO is not stored in the repository. GitHub Actions builds it and keeps the file for 14 days.

1. Install [Rufus 4.x](https://rufus.ie) on Windows. Use the official download from that site.
2. On GitHub, open the repository, then **Actions**, then **Build ISO**, then **Run workflow**.
   - **Profile:** `desktop` for the windowed system with the assistant. `slim` is a text console only.
   - **Bundle runtimes:** `0` finishes sooner. `1` compiles llama.cpp and whisper.cpp into the image.
3. When the run is green, open it and download the artifact named `hearthos-amd64-iso`. Unzip it. You should see `hearthos-amd64.iso` and `SHA256SUMS`.
4. In PowerShell, from the folder that contains those files, check the download:

```powershell
Get-FileHash .\hearthos-amd64.iso -Algorithm SHA256
Get-Content .\SHA256SUMS
```

The two hashes must match.
5. Plug in a USB stick of at least 8 GB. Use 32 GB if you want the assistant’s memory to survive a reboot. Rufus erases the stick.
6. Open Rufus and set it like this:

| Rufus field | Setting |
| --- | --- |
| Device | your USB stick |
| Boot selection | `hearthos-amd64.iso` |
| Image option | **Write in ISO Image mode** if Rufus asks. DD mode also boots. The persistence slider exists only in ISO mode. |
| Partition scheme | **GPT** on a PC from the last decade. **MBR** for an old BIOS-only PC, or for one stick that should boot both ways. |
| Target system | **UEFI (non CSM)** when the scheme is GPT. **BIOS or UEFI** when the scheme is MBR. |
| File system | **NTFS** |
| Cluster size | default |
| Volume label | `HEARTHOS` |
| Persistent partition size | 4 GB or more, when the slider appears. 8 GB on a 32 GB stick is a practical size. |

NTFS is the boot volume. It has no 4 GB file limit, and it keeps a journal, so a stick pulled out mid-write is less likely to lose the whole directory than FAT32. Rufus 4 adds a tiny FAT boot partition of its own (UEFI:NTFS, Secure Boot signed) so the PC can start, then reads the image from the NTFS volume. Leave that small partition alone.

exFAT is a strong flash format, and its UEFI driver cannot be Secure Boot signed, so Rufus does not offer it for Linux images. The persistence area Rufus adds is ext4. A later install to an internal disk uses btrfs. Those two are the formats Linux actually runs on.

7. Click **Start**. If a second prompt asks ISO or DD, choose **ISO Image mode**.
8. Restart the PC, open the firmware boot menu, and choose the USB stick. Common keys are F12 (Dell, Lenovo, Framework), Esc then F9 (HP), and Esc or F8 (ASUS). The live account is `hearth` with password `hearth`.

If the **Build ISO** workflow has never been run, or the artifact is older than 14 days, there is nothing for Rufus to write. Run the workflow again. Cloning the source and selecting the repository folder in Rufus will not boot.

## Why Debian

The image is Debian 13 (Trixie), built with Debian’s `live-build`. That stack is the one that already produces hybrid ISOs: the same file boots on UEFI and on legacy BIOS, and Rufus, balenaEtcher, and Ventoy can write it. Debian packages Calamares, NetworkManager, GRUB, a signed shim, btrfs, and snapper. The stable release is supported for years, which matters more for a USB you might boot next month than a rolling snapshot does.

Arch’s `archiso` is a good builder too. It is a worse fit for “write this on Windows with Rufus and keep a persistence partition,” because the Debian live layout is the one Rufus already knows how to persist.

## What you need

| Use | Memory | Notes |
| --- | --- | --- |
| Boot the desktop and use files, reminders, and system tools | 4 GB RAM | 2 GB can reach a text console. The desktop is tight there, and no pinned model fits. |
| Smallest local model, Qwen2.5 0.5B (about 470 MB) | 4 GB RAM | This is the automatic choice from 3.5 GB up to 7 GB. |
| Recommended daily use, Qwen2.5 1.5B (about 1.1 GB) | 8 GB RAM | Comfortable for the desktop and a small model together. |
| Qwen2.5 3B (about 2.1 GB) | 16 GB RAM | |
| Qwen2.5 7B, two files, about 4.7 GB | 32 GB RAM | |

Any 64-bit PC (amd64) works. A GPU is not required. Model weights stay on the CPU unless you set `HEARTH_GPU_LAYERS` to a number greater than 0 before starting the assistant. The USB stick should be at least 8 GB. Use 32 GB if you want a persistence area for the assistant’s memory and skills.

The first boot downloads the model that fits the machine, with a progress bar and a Cancel button. That download is the network use. After it finishes, answers are computed locally.

## Build the ISO

On a Debian machine, or inside the Debian container below:

```bash
sudo ./build/build-iso.sh
```

The image is written to `out/hearthos-amd64.iso`, with `out/SHA256SUMS` beside it. The build prints the file size when it finishes.

Useful switches:

- `HEARTH_PROFILE=slim` builds a console image without the desktop, Firefox, or Calamares. The assistant still starts.
- `HEARTH_PROFILE=desktop` is the default. It includes the Jarvis shell on Openbox, Firefox ESR, NetworkManager, and Calamares.
- `BUNDLE_RUNTIMES=1` compiles pinned `llama.cpp` and `whisper.cpp` into the image and downloads the Whisper tiny model (about 74 MB) after checking its checksum. The default is `1`. Set `BUNDLE_RUNTIMES=0` for a faster image build; you can compile the same runtimes later with `sudo hearth-setup-runtimes`.
- `INCLUDE_NONFREE_FIRMWARE=1` adds Debian’s `non-free-firmware` archive. Those blobs are not open source. Many laptop Wi-Fi chips need them. Leave this unset for an image built only from Debian `main`. Wired Ethernet and some Atheros Wi-Fi chips work without it.

A GitHub Actions workflow, `.github/workflows/iso.yml`, builds an ISO when you run it by hand or push a `v*` tag, and uploads `out/hearthos-amd64.iso` as an artifact. The default CI profile is `slim` so the hosted runner has enough disk. Unit tests run on every push from `.github/workflows/tests.yml`.

### Windows, with Docker

1. Install Docker Desktop and turn on the WSL2 backend.
2. Clone this repository.
3. In PowerShell, from the repository folder:

```powershell
docker build -t hearthos-builder -f build/Dockerfile .
docker run --privileged --rm -v ${PWD}:/src hearthos-builder
```

`--privileged` is required. live-build creates chroots and loop mounts. The ISO appears as `out\hearthos-amd64.iso`.

### Windows, with WSL2 and no Docker

1. Install Ubuntu from the Microsoft Store (WSL2).
2. In the Ubuntu shell, `sudo apt update && sudo apt install -y git ca-certificates`.
3. Clone this repository inside the Linux filesystem (`~/hearthos`), not under `/mnt/c`. Building on the Windows drive is much slower.
4. Run `sudo ./build/build-iso.sh`. The script bootstraps a Debian trixie chroot when the host is not Debian, then builds the ISO there.
5. Copy `out/hearthos-amd64.iso` to Windows, for example `cp out/hearthos-amd64.iso /mnt/c/Users/you/Downloads/`.

## Flash it with Rufus

The settings are the same when the ISO was built on your own PC. The download path is in [Make a USB stick from GitHub](#make-a-usb-stick-from-github).

Use Rufus 4.x on Windows. These are the settings that match this hybrid Debian image.

1. **Device:** your USB stick. Rufus will erase it.
2. **Boot selection:** `hearthos-amd64.iso`.
3. **Image option:** when Rufus asks how to write the image, choose **Write in ISO Image mode**. That is the mode that can add persistence. DD Image mode also boots, because the ISO is hybrid, and it does not offer the persistence slider.
4. **Partition scheme and target system,** pick one:
   - Modern PC (the usual choice): **GPT** and **UEFI (non CSM)**.
   - Old BIOS-only PC, or one stick that should boot both BIOS and UEFI: **MBR** and **BIOS or UEFI**.
5. **File system:** **NTFS**. Leave the cluster size on the default. Rufus adds its own small UEFI boot partition so the stick still starts. If that menu is locked, the ISO has no file over 4 GB and Rufus has kept a simpler layout; choose NTFS whenever the menu lets you.
6. **Volume label:** `HEARTHOS` is fine.
7. **Persistent partition size:** if the slider appears, set it to at least 4 GB. 8 GB on a 32 GB stick is a practical size. This ext partition is where the assistant’s memory, skills, and your files survive a reboot. The image already puts `persistence` on the kernel command line, which is the Debian keyword (Ubuntu uses `persistent`).
8. Click **Start**.

If the persistence slider never appears, Rufus did not treat the file as a Debian live image. The stick still boots. Add persistence from the booted system, or from any Linux machine, with the steps in the next section.

### Etcher and Ventoy

**balenaEtcher** writes the image in the same raw style as Rufus DD mode. Pick the ISO, pick the stick, and flash. It boots on UEFI and BIOS. Etcher does not add a persistence partition.

**Ventoy:** install Ventoy on the stick, then copy `hearthos-amd64.iso` onto the Ventoy data partition and boot that file from the Ventoy menu. Persistence is not automatic. Use the partition method below on a second stick, or install to a real disk.

### Persistence by hand

Debian live looks for a filesystem labeled `persistence` with a `persistence.conf` file in its root. From a Linux machine, after the ISO is written and the stick has free space:

```bash
sudo mkfs.ext4 -L persistence /dev/sdX3
sudo mount /dev/sdX3 /mnt
echo '/ union' | sudo tee /mnt/persistence.conf
sudo umount /mnt
```

Replace `/dev/sdX3` with the new partition. A copy of a narrower config, which persists only the home directory and the assistant’s state, is shipped at `/usr/share/hearth/persistence.conf`. `/ union` is what Rufus writes, and it is the right default.

The boot menu already includes `persistence`. If a volume with that label is present, it is used. If it is not, the system still boots and prints that no persistence volume was found.

## Boot from the USB stick

Restart the PC and open the firmware boot menu. Common keys:

| Machines | Key |
| --- | --- |
| Dell | F12 |
| HP | Esc, then F9 |
| Lenovo ThinkPad | F12 |
| Lenovo other | Enter, then F12, or Fn+F12 |
| ASUS | Esc or F8 |
| Acer | F12, after enabling the F12 boot menu in firmware setup |
| Framework | F12 |
| Microsoft Surface | hold Volume Down while pressing Power |
| If none of those work | try Esc, F10, F11, and F12 |

Choose the USB device. On a UEFI machine it may be listed twice; prefer the entry that says UEFI.

**Secure Boot.** The image is built with `--uefi-secure-boot auto`, so live-build uses Debian’s signed shim and signed GRUB when those packages match. Many PCs will boot it with Secure Boot left on. If the firmware stops at a security violation, turn Secure Boot off, boot, and install. You can turn Secure Boot back on later only if the installed disk still uses Debian’s signed shim.

The live account signs in by itself.

- Username: `hearth`
- Password: `hearth`

That password is public. It is only for the live session. The installer asks for a real password when you copy the system to a disk.

## First run

The Jarvis shell starts along the bottom of the screen, and Firefox opens Hearth at `http://127.0.0.1:7777/`. The page is served on this computer only. If the window does not open, press **Hearth** on the bar, or run `hearth status` in a terminal.

On a machine with enough memory, the assistant starts downloading the matching Qwen2.5 model. The sidebar shows the percent complete. Cancel stops it. The weights are the official GGUF files from Qwen, checked against the SHA-256 values in `agent/hearth/data/models.json`. Their license is Apache-2.0.

Until a model is present, plain requests still work: `disk space`, `remind me to stretch in 5 minutes`, `search for local models`, `run echo hello`. A model is what unlocks free-form conversation.

Speech is optional. espeak-ng can read replies aloud when you turn voice on in Settings. `sudo hearth-setup-runtimes` builds Whisper for the microphone and llama.cpp if they were not baked into the image. Piper is installed from Debian; it is used when a voice model is placed in `/usr/share/hearth/voices/`. A wake word is used only if the optional `openWakeWord` package is installed. The default is push-to-talk, and the microphone audio stays on this machine. The browser’s cloud speech recognition is not used.

## Install to a disk

From the desktop, open **Install JarvisOS**. That starts Calamares, which copies the live system onto the disk you choose. The default filesystem choice is btrfs so snapper can take snapshots.

Or, from a terminal, for a scripted layout (a small BIOS boot partition, a 512 MB EFI partition, and the rest btrfs):

```bash
sudo hearth-install /dev/sdX
```

Type the device name and then `INSTALL` when asked. The script refuses to erase the USB stick you booted from. It also refuses a disk that still has a mounted partition. This path is destructive. Read the device name twice.

After installation, remove the USB stick and boot the disk. The live password and the passwordless sudo rule are removed. You sign in with the account you created. Package updates are normal Debian updates:

```bash
sudo apt update && sudo apt upgrade
```

Kernel upgrades on a persistent USB are unreliable. Install to a disk if you want ongoing updates. To update the assistant itself on an installed system, replace `/usr/lib/hearth/hearth` from a newer copy of this repository and run `sudo systemctl restart hearth`.

## What the assistant will and will not do

Every tool is `allow`, `ask`, or `deny`. Safe reads such as `echo` and `df` run immediately. Installing a package, connecting to Wi-Fi, and writing a file ask first. Deleting a file, removing a package, and rolling back a snapshot also require you to type `YES`.

These are refused even if you would have confirmed them:

- erasing the root filesystem (`rm -rf /`)
- fork bombs
- changing the audit log or the local UI token from the shell

The assistant can draft a skill when you repeat the same request three times. The draft is tested in bubblewrap, which has no network and no write access to the rest of the system. It is not saved until you approve it in the Skills panel. Approval commits it to a git repository at `/var/lib/hearth/skills`. Rolling that back asks for `YES` and reverts the last commit. Package installs and other system changes take a snapshot first: snapper when the disk is btrfs, otherwise a tar snapshot of the assistant’s state.

An audit log at `/var/lib/hearth/audit.log` records the tool, the decision, and the outcome. Passwords and API keys are stored as `***` in that log.

## Security and privacy

- The assistant listens on `127.0.0.1` only. Pages from other sites cannot call it: the API requires a token that is embedded in the local page, and it rejects foreign `Origin` headers.
- Any person who can already use the computer can open the page. This is a single-user system, not a multi-user server.
- The service runs as root so that, after you confirm, it can install packages and change Wi-Fi. Confirmation is the boundary. Do not treat the chat box as a place to paste commands you have not read.
- Web search sends the query to DuckDuckGo’s instant-answer service. The reply says so. Set that tool to `ask` or `deny` in Settings if you do not want queries to leave the machine.
- Cloud models stay off. Turning them on stores the key in `/var/lib/hearth/secrets/cloud.key` (mode 0600) and sends prompts only to the `https://` URL you typed. The key is not written into settings or the audit log.
- There is no project telemetry. Firefox ESR is installed with a policy that turns off its telemetry and study pings.
- USB persistence is not encrypted. Anyone who picks up the stick can read it. Install to a disk, and use full-disk encryption from Calamares, if the data matters.
- Skills do not run as root. Without bubblewrap they are not run at all.
- The live image’s password is `hearth` on purpose, so you can try it. Change it by installing, or change it in a persistent session with `passwd`.

## Licenses

JarvisOS’s own code, build scripts, and documentation are GPL-3.0. See `LICENSE`. The ISO you build is a collection of other people’s work under their own licenses. The main ones:

| Piece | License |
| --- | --- |
| Hearth assistant, UI, build scripts | GPL-3.0 |
| Debian packages in the image, including the kernel | the package’s own license, mostly GPL-2.0 or GPL-3.0 |
| Linux kernel | GPL-2.0 |
| live-build, GRUB, Calamares, snapper | GPL-3.0 or GPL-2.0 |
| Firefox ESR | MPL-2.0 |
| Python | PSF License |
| llama.cpp and whisper.cpp | MIT |
| Piper (Debian package) and espeak-ng | see `/usr/share/doc/piper/copyright` and GPL-3.0 for espeak-ng |
| openWakeWord, if you install it | Apache-2.0 |
| Qwen2.5 GGUF weights downloaded at first boot | Apache-2.0 |
| bubblewrap, NetworkManager, Openbox | the corresponding GPL or LGPL |

No component in the default build requires a paid license or an API key.

## Desktop

The desktop profile is a window manager, not a full desktop environment. Openbox places windows. picom adds soft shadows and slightly rounded corners. `jarvis-shell` is one GTK process: a dark bottom bar with the clock and calendar, Wi-Fi, battery, brightness, and volume, plus a launcher and a power menu. dunst shows notifications. The accent is the same ember used in Hearth. The **Hearth** button opens the assistant, and the assistant also opens at login. Everyday tools in the launcher are a terminal, file manager, text editor, image viewer, media player, PDF viewer, Firefox, calculator, and a screenshot command. GNOME, KDE, and Xfce are not installed, and there is no second web browser.

Colibri is optional and is not in the image. **Colibri setup** in the Jarvis menu clones it and runs `coli setup --yes`, which picks a model for this machine. The full GLM-5.2 needs about 430 GB of NVMe and is very slow on a laptop. Smaller models are the practical choice. When Colibri is running, Hearth talks to `http://127.0.0.1:8000/v1`. When it is not, Hearth keeps its built-in tools.

## Layout

- `agent/hearth/` is the assistant. `python3 -m pytest` runs its tests.
- `live/` is the live-build configuration: package lists, the systemd unit, Calamares, and the installer.
- `build/build-iso.sh` builds the ISO. `build/Dockerfile` is the container version. `build/qemu-boot-test.sh` boots it under QEMU and waits for the assistant to answer.

```bash
python3 -m pytest -q
sudo ./build/build-iso.sh
sudo ./build/qemu-boot-test.sh both out/hearthos-amd64.iso
```
