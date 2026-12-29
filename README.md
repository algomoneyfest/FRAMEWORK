# Codex ↔ VS Code Bridge

**Send a task once. Check progress locally. Read the result when it’s ready.**

[Follow @AMoneyfest on X](https://x.com/AMoneyfest) · [Donate](#donations) · [Guía en español](#guía-en-español)

A Windows CLI, Python module and small VS Code extension for people who run long research jobs in GitHub Copilot Chat. A local assistant such as Codex with shell access can use this bridge to address an existing VS Code thread by workspace and ID. You can run the same commands yourself from PowerShell.

For example, a trader can leave a backtest running, check two research threads every ten minutes and read the final answers without sending repeated “Are you done?” prompts. This repository includes only the bridge. It has no broker connection, trading strategies or market data.

| Action | What happens |
| --- | --- |
| `list`, `status`, `wait`, `result` | Read saved VS Code data locally. These commands make zero model requests. |
| `doctor`, `probe` | Check the local extension and the selected thread without submitting a prompt. |
| `send`, `batch` | Submit text to Copilot Chat. Its model, permissions, plan and usage limits apply. |

**Token use.** Run polling in a local script. Asking a model to run each check or summarize each result can still use tokens. The bridge does not connect a standalone ChatGPT web chat to your PC. Your assistant needs permission to run local commands.

## Quick start

Use Windows, Python 3.10 or newer, and stable desktop VS Code 1.138 or newer with Copilot Chat configured. Open a trusted local project and start a chat there. The bridge uses VS Code’s local session format and internal commands, which can change between versions. Run the checks below after an update.

### 1. Download and check your workspace

```powershell
git clone https://github.com/algomoneyfest/FRAMEWORK.git
cd FRAMEWORK
python bridge.py workspaces
python bridge.py list --limit 10
```

You can also download **Code → Download ZIP** and open PowerShell in the extracted folder. Reading saved chats needs only the Python standard library. For an optional editable installation, run `python -m pip install -e .` and use `python -m vscode_bridge` from any directory.

### 2. Bind a stable alias

Copy the full `target` value from the list. Replace the placeholder in the first command. Check the workspace and title before sending. Different workspaces can contain identical session IDs.

```powershell
python bridge.py bind research "<paste-target-here>"
python bridge.py status research
python bridge.py result research
```

### 3. Enable sending only for a trusted project

Check that `code --version` works. The installer builds a VSIX from the three extension files and installs it through the VS Code CLI. Reload the VS Code window after installation. Use your actual workspace name or key in place of `demo`.

```powershell
python install.py
python bridge.py enable demo
python bridge.py doctor demo
python bridge.py probe research
```

Review the selected thread, model, mode and permissions. Choose a low-privilege chat for your first test. If the probe reports a mismatch, open the target chat in VS Code and try the probe again.

### 4. Send one instruction

This example expects an existing idle conversation. The request ID check prevents a send based on stale history. Reuse the same delivery ID only to check or retry the same operation.

```powershell
$s = (python bridge.py status research | ConvertFrom-Json).research
if ($s.blocked -or !$s.last_id) { throw "Check the thread before sending." }
python bridge.py send research --expected $s.last_id --delivery demo-review-001 --text "Summarize the last completed test in three lines. Do not edit files."
python bridge.py receipt demo-review-001
```

For longer messages, replace `--text "..."` with `--file .\task.txt` (UTF-8, up to 48,000 bytes). With explicit permission to change focus, `--select` lets VS Code open the matching chat in an editor. The bridge uses internal VS Code commands. It needs no mouse clicks, keyboard simulation or screenshots.

### 5. Wait locally and inspect the result

```powershell
python bridge.py wait research --interval 600 --timeout 7200
python bridge.py status research
python bridge.py result research
```

`wait` polls the saved state for up to two hours in this example. It returns early when the state leaves `running` or `waiting`. To retrieve a specific saved answer, use `result research --request <request_id>`. A receipt may confirm delivery before VS Code saves a request ID.

## Several threads in Python

Bind your own aliases first. Run the example from the repository or install the package in editable mode. It makes read-only local checks, reports changes and stops after two hours at most.

```python
from time import sleep
from vscode_bridge import Bridge

bridge = Bridge()
aliases = ["research", "validation"]
previous = {}
for check in range(13):
    snapshot = bridge.statuses(aliases)
    states = {key: value.get("state", "unknown") for key, value in snapshot.items()}
    if states != previous:
        print(states, flush=True)
        previous = states
    if all(v in {"completed", "cancelled", "failed", "empty"} for v in states.values()):
        break
    if check < 12:
        sleep(600)
```

For explicit batch sends, use a local JSON object mapping aliases to messages and run `python bridge.py batch tasks.json --batch-id demo-batch-001`. Each delivery is independent. A failure on one thread does not undo earlier messages.

## Delivery and troubleshooting

- **sent** confirms the message reached the thread. Verify the answer and expected output files separately.
- **unknown / in_flight** means delivery is uncertain. Check the receipt, status and chat before considering another send. A new delivery ID can duplicate the request.
- **stale** means a request has gone more than 20 minutes without a saved update. A chat may still be working. An empty reply or a completed turn alone cannot verify a finished backtest.
- **other_session_or_changed_history** means the target or history did not match. Check the workspace, chat and last ID again. Avoid switching chats while sending.
- **Offline extension**. Check the workspace is enabled and trusted, reload VS Code and run `doctor`. Remote windows, unsaved conversations and cloud-only chats are outside this bridge’s scope.

## Privacy and safety

The extension uses per-workspace files under `%APPDATA%\CodexVSCodeBridge\v1` and opens no network listener. Anyone with write access to that directory may be able to submit prompts to enabled chats. Keep its contents private. Prompts pass through local files and can be saved in chat history and processed by the configured AI service. Never include passwords, private keys or account credentials. A chat in agent mode can modify files or execute commands with its existing permissions.

```powershell
python bridge.py disable demo
python install.py --uninstall
```

Disabling sends leaves existing chats and running jobs alone. Uninstalling the extension preserves local aliases and receipts.

## Tests

Use Python and Node.js 22 or newer. The tests use simulated workspaces and chats.

```powershell
python -m unittest discover -s tests -v
node --test tests/dispatch.test.js
python install.py --build-only bridge.vsix
```

## Guía en español

Este puente permite enviar una instrucción desde Codex con acceso local a un hilo existente de Copilot Chat en VS Code. Podés dejar que un script consulte el estado de varios trabajos cada diez minutos sin hacer nuevas llamadas a un modelo. Los mensajes que enviás y los resúmenes que pedís a una IA sí pueden consumir tokens.

1. Descargá el repositorio y ejecutá `python bridge.py list`. Copiá el campo `target` de tu hilo y asignale un alias con `python bridge.py bind research "<target>"`.
2. Para consultar, usá `python bridge.py status research`. Para enviar mensajes, instalá la extensión con `python install.py`, recargá VS Code y habilitá solo tu proyecto con `python bridge.py enable <espacio>`.
3. Comprobá el destino con `doctor` y `probe`. Revisá los permisos antes de usar el ejemplo de envío del paso 4.
4. Ejecutá `python bridge.py wait research --interval 600 --timeout 7200` y consultá `python bridge.py result research`. Verificá que se hayan generado los archivos que esperabas antes de dar por terminado un trabajo.

## Donations

If this bridge saves you time, you can support **Algomoneyfest**. Donations are optional. Confirm the asset, network and full receiving address in your wallet before sending.

| Asset | Network | Receiving address |
| --- | --- | --- |
| BTC | Bitcoin mainnet | `bc1q982kzdhqpnx4d6g7hraxznelr5vasztg4crprg` |
| USDT | TRON (TRC-20) | `TCTHUuN89nB9FEssRVuY4V9ubSm2ZPj4GQ` |
| USDT | Ethereum (ERC-20) | `0x4587Cc04567C718Fa8174FAD0c8b9d36a2f1B81E` |
| USDT | Polygon PoS | `0x4587Cc04567C718Fa8174FAD0c8b9d36a2f1B81E` |
| SOL | Solana mainnet | `3Rcpk6Z5qL7zERjamUNLx6f1bwBy1RZRXZs1h1UVpJCd` |

[Verify the published addresses](https://github.com/algomoneyfest/orbital-link-homebound/blob/main/donations.md) · [Follow @AMoneyfest on X](https://x.com/AMoneyfest)
