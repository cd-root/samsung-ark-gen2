# Deskflow 1.27.0 Setup Guide (One Step at a Time)

**Scope:** Seamless vertical mouse-over switching + bidirectional shared clipboard between **PC1 (`TOPPC`, top pane, `192.0.2.20`)** and **PC2 (`BOTTOMPC`, bottom pane, Windows laptop)** in the stacked Ark layout.

**Before you start (no action needed here):**
- Both PCs must be on the same home LAN, with PC1 at `192.0.2.20`.
- **Resolution note:** PC2 resolution changes are fine — Deskflow maps the horizontal crossing edge proportionally. With PC1 at `3840x1080` and PC2 at `1920x1080`, crossing at 50% width on PC1 lands at 50% width on PC2 (not 1:1 pixels). If PC2 later runs `3840x1080`, it automatically becomes 1:1 with zero config changes.
- **One step at a time:** Do only the current numbered step, check **Success looks like**, and send the **Reply** before moving to the next step.

---

## Phase 1 — Install Deskflow 1.27.0 Portable on Both PCs

### Step 1 — Download Deskflow 1.27.0 portable on PC1
- **Action:** On **PC1**, download the Windows x64 portable `.zip` from the official release page: `https://github.com/deskflow/deskflow/releases/tag/v1.27.0`.
- **Success looks like:** The Deskflow `1.27.0` Windows x64 portable `.zip` file is in your PC1 Downloads folder.
- **Reply:** `Step 1 done` (or paste any error).

### Step 2 — Extract Deskflow 1.27.0 on PC1
- **Action:** On **PC1**, extract the `.zip` into a clean folder such as `C:\Tools\Deskflow-1.27.0\`.
- **Success looks like:** `C:\Tools\Deskflow-1.27.0\` contains `deskflow.exe` (and/or `deskflow-core.exe`).
- **Reply:** `Step 2 done` and confirm the folder path you used.

### Step 3 — Load the prepared PC1 server config
- **Action:** On **PC1**, create the `settings` subfolder inside your extracted Deskflow folder (if it does not exist) and copy `D:\Projects\research\samsung-ark-gen2\impl\deskflow\deskflow-pc1.ini` to `C:\Tools\Deskflow-1.27.0\settings\Deskflow.conf`.
- **Success looks like:** `C:\Tools\Deskflow-1.27.0\settings\Deskflow.conf` exists and is non-empty.
- **Reply:** `Step 3 done`.

### Step 4 — Download Deskflow 1.27.0 portable on PC2
- **Action:** On **PC2** (the laptop), download the exact same Windows x64 portable `.zip` from `https://github.com/deskflow/deskflow/releases/tag/v1.27.0`.
- **Success looks like:** The Deskflow `1.27.0` Windows x64 portable `.zip` file is in your PC2 Downloads folder.
- **Reply:** `Step 4 done`.

### Step 5 — Extract Deskflow 1.27.0 on PC2
- **Action:** On **PC2**, extract the `.zip` into a clean folder such as `C:\Tools\Deskflow-1.27.0\`.
- **Success looks like:** `C:\Tools\Deskflow-1.27.0\` on PC2 contains `deskflow.exe`.
- **Reply:** `Step 5 done`.

---

## Phase 2 — Start PC1 Server & Configure PC2 Client

### Step 6 — Open Deskflow on PC1 and verify loaded settings (do NOT start server yet)
- **Action:** On **PC1**, double-click `deskflow.exe` and inspect the main window and settings without clicking Start.
- **Success looks like:** Mode is **Server**, computer name is `TOPPC`, bind interface is `192.0.2.20`, TLS + fingerprint check are **ON**, Clipboard sharing is **ON**, external config points to `D:/Projects/research/samsung-ark-gen2/impl/deskflow/deskflow-server.conf`, and core did NOT auto-start.
- **Reply:** `Step 6 done` (or report any field that looks different or shows a `[VERIFY ON FIRST RUN]` mismatch).

### Step 7 — Start the Deskflow server on PC1 (Firewall: Private ONLY)
- **Action:** On **PC1**, click **Start** in Deskflow. If Windows Defender Firewall pops up, check **Private networks** ONLY (leave **Public networks** UNCHECKED) and click **Allow**.
- **Success looks like:** Deskflow on PC1 shows server running / waiting for clients on `192.0.2.20` with TLS active, and displays PC1's local TLS fingerprint.
- **Reply:** `Step 7 done` (and note whether a firewall prompt appeared).

### Step 8 — Open Deskflow on PC2 and enter Client settings
- **Action:** On **PC2**, double-click `deskflow.exe` and set the fields from `PC2-CLIENT-CHECKLIST.md`: Mode = **Client** (desktop/manual), Computer Name = `BOTTOMPC`, Server = `192.0.2.20`, TLS = **ON**, Check Peer Fingerprints = **ON**, Autostart = **OFF**.
- **Success looks like:** All fields match `PC2-CLIENT-CHECKLIST.md` and Deskflow is ready to connect.
- **Reply:** `Step 8 done`.

### Step 9 — Connect PC2 to PC1 (Firewall: Private ONLY)
- **Action:** On **PC2**, click **Start** / **Connect**. If Windows Defender Firewall prompts on PC2, check **Private networks** ONLY (leave **Public networks** UNCHECKED) and click **Allow**.
- **Success looks like:** A TLS fingerprint trust prompt appears on PC1 and/or PC2.
- **Reply:** `Step 9 done` and state which PC(s) show a fingerprint prompt.

---

## Phase 3 — Mutual TLS Fingerprint Verification

### Step 10 — Verify and trust PC2's fingerprint on PC1
- **Action:** On **PC1**, compare the fingerprint shown in the trust prompt against the local fingerprint displayed in **PC2**'s Deskflow window; if they match character-for-character, click **Trust** on PC1.
- **Success looks like:** PC1 accepts `BOTTOMPC` without a certificate error.
- **Reply:** `Step 10 done — fingerprints matched` (or `MISMATCH — stopped`).

### Step 11 — Verify and trust PC1's fingerprint on PC2
- **Action:** On **PC2**, compare the fingerprint shown in the trust prompt against the local fingerprint displayed in **PC1**'s Deskflow window; if they match character-for-character, click **Trust** on PC2.
- **Success looks like:** Both PC1 and PC2 show **Connected** (TLS active) in Deskflow.
- **Reply:** `Step 11 done — connected`.

---

## Phase 4 — Seam Crossing & Clipboard Tests

### Step 12 — Test crossing top -> bottom (PC1 to PC2)
- **Action:** Open a blank Notepad window on **PC2**, then move the mouse on **PC1** straight down across the bottom edge of the top pane onto **PC2** and type `hello-pc2`.
- **Success looks like:** The cursor enters PC2 smoothly across the horizontal seam (mapped proportionally if PC2 is `1920x1080`) and `hello-pc2` appears on PC2.
- **Reply:** `Step 12 done` (plus a quick note on mouse feel).

### Step 13 — Test crossing bottom -> top (PC2 to PC1)
- **Action:** Move the mouse on **PC2** straight up across the top edge of the bottom pane back onto **PC1**, then click a blank Notepad on PC1 and type `hello-pc1`.
- **Success looks like:** The cursor returns smoothly to PC1 and `hello-pc1` appears on PC1. (Confirm moving off the left/right edges of PC1 does NOT wrap to PC2.)
- **Reply:** `Step 13 done`.

### Step 14 — Test clipboard PC1 -> PC2
- **Action:** On **PC1**, type `ARK-CLIP-1-TO-2`, select it, press `Ctrl+C`, move the mouse down to **PC2**, click inside PC2's Notepad, and press `Ctrl+V`.
- **Success looks like:** `ARK-CLIP-1-TO-2` pastes into PC2's Notepad.
- **Reply:** `Step 14 done — clipboard 1->2 works` (or report if it did not paste).

### Step 15 — Test clipboard PC2 -> PC1
- **Action:** On **PC2**, type `ARK-CLIP-2-TO-1`, select it, press `Ctrl+C`, move the mouse up to **PC1**, click inside PC1's Notepad, and press `Ctrl+V`.
- **Success looks like:** `ARK-CLIP-2-TO-1` pastes into PC1's Notepad.
- **Reply:** `Step 15 done — clipboard 2->1 works` (or report if it did not paste).

---

## Phase 5 — Daily Use, Autostart Decision & Rollback

### Step 16 — Note built-in cursor lock & decide on autostart
- **Action:** Decide whether you want to keep **manual start** (recommended for now) or later switch to Windows service / login autostart. (Tip: press **Scroll Lock** any time to lock the cursor to the current PC during gaming or precision work; dead-corners and switch-delay stay OFF unless you want accidental-cross protection later.)
- **Success looks like:** You have chosen manual start for initial burn-in (recommended) or noted your autostart preference.
- **Reply:** `Step 16 done — keep manual` (or `Step 16 done — want autostart later`).

### Step 17 — Stop sharing (normal end of session)
- **Action:** When done, click **Stop** in Deskflow on **PC2**, then click **Stop** in Deskflow on **PC1**, and close both Deskflow windows.
- **Success looks like:** Both Deskflow tray/GUI windows are closed and each PC uses only its own local input.
- **Reply:** `Step 17 done — stopped`.

### Step 18 — Full rollback / uninstall (only if you want to remove Deskflow completely)
- **Action:** After Step 17, delete the extracted `C:\Tools\Deskflow-1.27.0\` folder on **PC1** and on **PC2** (and optionally remove the Deskflow entry from Windows Defender Firewall -> Inbound Rules).
- **Success looks like:** No Deskflow binaries, settings, or background services remain on either PC.
- **Reply:** `Step 18 done — uninstalled`.
