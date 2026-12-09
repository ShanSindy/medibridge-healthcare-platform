# Docker Desktop and WSL 2 setup on Windows (for the maintainer)

**Status: instructions only. Nothing here has been run.** Installing Docker Desktop and enabling WSL 2
change Windows features and need the maintainer's decision. The steps are written from general knowledge
of the products and have not been checked on this machine; **check each step against the current
official pages before running it** (links at the end), because installers and menu names change.

Cost: $0. Docker Desktop is free for personal use, education, non-commercial open source and small
businesses (the licence page gives the exact limits). WSL 2 is a free Windows feature. No account, card or
payment information is needed to follow this guide. If any screen asks for payment, stop.

The development machine runs Windows 11 Home. Home has no Hyper-V, so the **WSL 2 backend is the only
Docker Desktop mode available**; this guide uses it.

## 1. Read-only checks first (safe)

Run in a normal PowerShell window. These change nothing.

```powershell
wsl --status          # is WSL installed, and is the default version 2?
wsl -l -v             # installed distributions and their WSL version
Get-ComputerInfo -Property WindowsProductName, WindowsVersion, OsBuildNumber
Get-PSDrive C | Select-Object Used, Free        # want at least 10 GB free
```

Virtualization must be on: Task Manager, Performance, CPU, "Virtualization: Enabled". If it says
Disabled, it is switched on in the firmware (BIOS/UEFI) settings; that is a hardware setting and is left
to the maintainer.

Also stop long-running work first. Installing may ask for a restart.

## 2. Install WSL 2 (needs an administrator PowerShell and a restart)

```powershell
wsl --install --no-distribution     # WSL itself and the kernel; no Linux distribution is needed
wsl --update
wsl --set-default-version 2
```

Restart Windows when asked. Docker Desktop provides its own internal distributions, so a separate Ubuntu
is optional. If you want one for convenience, `wsl --install -d Ubuntu` adds it (free, a few hundred MB).

Check afterwards: `wsl --status` shows "Default Version: 2".

## 3. Install Docker Desktop

1. Download the installer from the official Docker Desktop for Windows page (link below).
2. Run it. Leave "Use WSL 2 instead of Hyper-V" selected. Accept the licence only if your situation is
   covered by the free terms.
3. Restart if asked, start Docker Desktop, and wait until it reports that the engine is running.
4. In Settings, General: keep "Use the WSL 2 based engine" on. Consider turning off "Start Docker Desktop
   when you sign in" so it does not use memory when unused. Skip any sign-in prompt; an account is not
   required to use the engine locally.

## 4. Optional: limit WSL 2 memory

By default WSL 2 may take up to about half of system RAM. To cap it, create `%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=4GB
processors=4
swap=2GB
```

Then run `wsl --shutdown` and restart Docker Desktop. 4 GB is enough for this stack (PostgreSQL, API,
nginx); raise it if image builds are slow or the frontend build is killed for lack of memory.

## 5. Verify the engine (no project code involved)

```powershell
docker version
docker compose version
docker run --rm hello-world
```

`docker run` downloads a tiny public image from Docker Hub (free, no login). All three commands should work
without an administrator window; if they report a permission error, sign out and in again so group
membership applies.

## 6. Run the MediBridge stack

Follow `docs/deployment/local-deployment.md` (section 1, and the acceptance criteria in section 9): generate secrets with
`scripts/make_local_secrets.py`, `docker compose config` (static validation), `docker compose build`,
`docker compose up -d`, then check `http://127.0.0.1:8080/` and `/api/ready`. The items that the static
review lists as "needs a real run" (`docs/deployment/static-review.md`) are what the first run must confirm;
record the outcome in the local-deployment document. The exact commands and expected results are in
`docs/deployment/first-run-verification.md`.

Keep the repository on the Windows drive and let Docker read it through the normal build context; the
repository's `.gitattributes` keeps shell scripts and Compose files on LF line endings, which matters
because the containers run Linux.

## 7. Day-to-day and cleanup

| Task | Command |
|---|---|
| Stop the stack, keep data | `docker compose down` |
| Stop and delete the database volume | `docker compose down -v` (destroys local data) |
| See disk use | `docker system df` |
| Remove unused images and build cache | `docker system prune` (asks first; removes only unused items) |
| Quit the engine | Docker Desktop, tray icon, Quit |

## 8. Rollback and uninstall

1. Docker Desktop: Settings, Troubleshoot, Clean / Purge data (optional), then Windows Settings, Apps,
   Installed apps, Docker Desktop, Uninstall.
2. Remove leftover data only if you want the disk back: the `docker-desktop` WSL distributions can be listed
   with `wsl -l -v` and removed with `wsl --unregister <name>` (this deletes that distribution's data).
3. WSL itself can be left installed; it is harmless. To remove it, use Windows Settings, Apps, Optional
   features / Windows features ("Windows Subsystem for Linux" and "Virtual Machine Platform"), then restart.
4. Delete `%UserProfile%\.wslconfig` if you created it.

## 9. Alternatives if Docker Desktop is not wanted

| Option | Trade-off |
|---|---|
| Docker Engine inside an Ubuntu WSL 2 distribution (Docker's apt instructions) | No Desktop licence terms to consider; no GUI; the repository is best cloned inside the Linux filesystem for speed |
| Podman Desktop with a compose provider | Open source; Compose compatibility differences are possible, and the stack has not been tried with it |

Neither alternative has been tried with this repository.

## Official references (check before use)

- Docker Desktop for Windows: <https://docs.docker.com/desktop/setup/install/windows-install/>
- Docker Desktop licence: <https://docs.docker.com/subscription-billing/desktop-license/>
- WSL installation: <https://learn.microsoft.com/windows/wsl/install>
- WSL configuration (`.wslconfig`): <https://learn.microsoft.com/windows/wsl/wsl-config>
