# Deskflow 1.27.0 — PC2 (Windows Laptop) Client Checklist

PC2 client configuration is entered in the Deskflow GUI (no server links file is needed on PC2). Use these exact values so PC2 matches PC1 (`impl/deskflow/deskflow-pc1.ini` and `impl/deskflow/deskflow-server.conf`).

## Exact PC2 GUI Fields

| Setting | Value | Notes |
| --- | --- | --- |
| Release version | `1.27.0` (Windows x64 portable) | Must match PC1's exact release (`v1.27.0`). |
| Mode | **Client** (desktop / manual mode) | Do not install as a Windows service yet. |
| Computer / Screen Name | `BOTTOMPC` | Exact uppercase match required by PC1 `deskflow-pc1.ini` and `deskflow-server.conf`. |
| Server IP / Address | `192.0.2.20` | PC1 Ethernet LAN IP. |
| Port | `24800` | Deskflow default port (`[VERIFY ON FIRST RUN]` if exposed in client GUI). |
| TLS Encryption | **Enabled** (`On`) | Must match PC1 (`tlsEnabled=true`). |
| Check Peer Fingerprints | **Enabled** (`On`) | Must match PC1 (`checkPeerFingerprints=true`); compare both local screens before trusting. |
| Clipboard Sharing | **Enabled** (`On`) | Controlled by PC1 server (`enableClipboard=true`); if PC2 GUI shows a local clipboard toggle, leave it ON (`[VERIFY ON FIRST RUN]`). |
| Start core with GUI / Autostart | **Disabled** (`Off`) | Keep manual start first until feel + clipboard are verified. |

## Windows Firewall Prompt (PC2)

If Windows Defender Firewall prompts when starting Deskflow on PC2:
- Check **Private networks** ONLY.
- Leave **Public networks** UNCHECKED.

## Resolution & Seam-Crossing Note

- PC2 resolution changes are fine — you do **not** need to edit any Deskflow config when PC2 changes resolution.
- Deskflow maps the horizontal seam proportionally: with PC1 at `3840x1080` (top) and PC2 at `1920x1080` (bottom), crossing at the midpoint of PC1 lands at the midpoint of PC2 (2:1 horizontal feel).
- If PC2 is later set to `3840x1080`, the crossing automatically becomes 1:1 pixel-aligned.
