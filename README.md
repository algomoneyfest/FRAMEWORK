# ChatGPT Codex ↔ VS Code Bridge for Algorithmic Trading

**Run a backtest in one VS Code chat and review the code in another. Check both from Python without sending a new prompt.**

Built by [Algomoneyfest](https://github.com/algomoneyfest) · [**Follow @AMoneyfest on X**](https://x.com/AMoneyfest) · [Donate](#donations) · [Español](#guía-en-español)

This Windows tool connects **OpenAI Codex** or any local command line to existing **GitHub Copilot Chat** conversations in **Visual Studio Code**. It gives algorithmic traders and quantitative developers a way to track long experiments without paying for repeated AI status requests.

**New in v1.2.0** · [Resume an interrupted study](#7-resume-an-interrupted-study) in the same VS Code chat after Codex acknowledges its notification. Each explicit continuation starts a new local watch. [Guía en español](#reanudar-un-estudio-interrumpido).

## What problem does the bridge solve?

A MetaTrader 5 (MT5) strategy optimization might run while you work on a different Expert Advisor. Give each thread a short alias and skip the repeated check-ins. The bridge checks the saved state locally, so you decide when a result needs another model call.

| Research workflow | Example task in VS Code | What the bridge does |
| --- | --- | --- |
| Python backtesting | Compare transaction costs in a parameter sweep | Send one instruction to the right thread and track its status |
| MQL5 development | Review an Expert Advisor before testing it in the MT5 Strategy Tester | Read a completed review by request ID |
| Quantitative research | Check that a walk-forward test produced its out-of-sample report | Monitor several chats, then retrieve the answer and verify the file locally |

The bridge handles messages. Your existing scripts and tools run the experiments. No trading strategy, broker login or order execution code is included.

## How to reduce token usage

A two-hour run with ten-minute checks takes 13 local reads including the initial one. The Python loop below sends **zero status prompts**. The initial research task, any model activity inside the VS Code chat and any AI summary still have their normal costs. Run the loop locally to keep the AI agent idle between updates.

```text
Codex or PowerShell  →  Python bridge  →  VS Code extension  →  selected Copilot Chat
Local status check   →  saved session  →  JSON on your PC
Optional watch       →  saved turn + output checks  →  one queued Codex notification
```

For a ChatGPT workflow, use a local Codex session that can execute shell commands. A standalone browser chat has no direct access to this CLI. You can also use it from Python without Codex.

| Action | What happens |
| --- | --- |
| `list`, `status`, `wait`, `result` | Read saved VS Code data locally. These commands make zero model requests. |
| `doctor`, `probe` | Check the local extension and the selected thread without submitting a prompt. |
| `send`, `batch` | Submit text to Copilot Chat. Its model, permissions, plan and usage limits apply. |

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

### 6. Notify an existing Codex chat when VS Code finishes

Use `watch` to avoid scheduled AI check-ins. A local Python process checks for file changes, waits for writes to settle and reads the saved VS Code turn. It can require one or more fresh output files before calling `codex queue --resume`. Only the notification and any resulting AI work can consume model tokens for this check. The original task in VS Code still has its own costs.

Install this package with `python -m pip install -e .` in an environment available to **both** the watcher and the destination Codex chat. Use a native Codex CLI with `codex queue --help` showing `--resume`. Enable the source workspace first. Run this PowerShell example from a local Codex thread after submitting a VS Code task. Replace the alias and expected report path.

```powershell
$s = (python -m vscode_bridge status research | ConvertFrom-Json).research
if (!$s.last_id -or !$env:CODEX_THREAD_ID) { throw "Check the source request and Codex destination." }
python -m vscode_bridge watch research --name study-001 --request $s.last_id --codex-thread $env:CODEX_THREAD_ID --require .\out\report.csv --notify-incomplete --background --desktop
python -m vscode_bridge watch-status study-001
```

From an ordinary shell, pass the receiving local Codex thread UUID explicitly. Each watch has its own unique name. Use multiple names for separate chats or requests. `--desktop` is optional on Windows and can bring the [destination chat](https://learn.chatgpt.com/docs/reference/commands) to the foreground via `codex://threads/<uuid>`. Omit it when a local daemon handles resume. A busy chat can leave the message queued until it becomes idle. Keep queuing enabled during the test and let the chat process the notice itself.

- The watcher pins the workspace, VS Code session, request and model. An unrelated request or model change stops it. A built-in automatic continuation is recognized. Optional `--prefix STUDY-1` follows subsequent instructions beginning with that exact word in the same thread. Use a unique job tag and include it in the initial prompt.
- With no `--require`, a successful saved turn generates `turn_ended`. Repeat `--require` for several files. Use a new output directory per run. Each file must be nonempty and modified at or after the original request. The `outputs_ready` notice still requires review of the contents. With missing files the watcher keeps waiting unless `--notify-incomplete` is set. That flag ends the watch with a single `incomplete` notice. Failed and cancelled turns have distinct events. A stale or waiting turn never counts as success.
- Defaults are `--interval 5 --settle 60 --timeout 86400` in seconds. The process must remain running. Check the PID from `watch-status` after a restart. Use `python -m vscode_bridge watch-run study-001` to resume a registered, unexpired watch after a process exit. `python -m vscode_bridge watch-stop study-001` requests cancellation before submission. An expired or stopped watch needs a fresh name.
- The bridge submits at most once per source request and destination on this machine. A second watcher for the same pair may yield `duplicate`. A timeout or unrecognized CLI response yields `uncertain`. Check the chat before taking further action. Repeated delivery attempts can create duplicate model turns.
- **Check the acknowledgement.** `queued` is a CLI receipt. A warning can mean the local daemon could not resume the chat, even with exit code zero. The arriving notice asks the **receiving Codex turn** to run `python -m vscode_bridge watch-ack <name> --code <one-time-code>`. Only the matching destination environment and code record `acknowledged`. Verify this in `watch-status` and inspect the reports before retiring a backup reminder. The acknowledgement is a local handshake, not authentication against other processes running as your user.
- The message contains a fixed instruction, the watch name, event type and a random acknowledgement code. It appears in the destination conversation and may trigger a model response with that chat's permissions. Use neutral names. The bridge keeps paths and receipts locally under `%APPDATA%\CodexVSCodeBridge\v1\watches`. It sends neither report contents nor VS Code replies to the queue. No network listener or direct writes to Codex chat storage are required.

#### Verify delivery before switching off scheduled checks

If you already use v1.0, update the checkout with `git pull --ff-only` from the repository directory and run `python -m pip install -e .` in your usual environment. The VS Code extension is unchanged. Confirm that both `python -m vscode_bridge watch --help` and `codex queue --help` work.

1. Use a harmless task in a trusted VS Code thread and a **new** report path. Start the watch from step 6. Let the destination Codex turn finish so it can process the message.
2. If Codex offers to enable queuing, enable it. Leave the notice in the queue. Manually redirecting or resending it would prevent this test from demonstrating automatic delivery.
3. Check `watch-status` for **both** `"status": "acknowledged"` and `"event": "outputs_ready"`. Inspect the actual report. Acknowledging an incomplete turn or an initial connection test only establishes receipt of that particular notice.
4. If the status remains `queued`, check the destination UUID and whether the chat is busy. A CLI warning can indicate a resume issue. Keep a fallback check until the full test succeeds. After a successful test, leave only the monitor you need.

### 7. Resume an interrupted study

Use this for long Python backtests, MQL5 development or other research in an existing Copilot Chat session. Enable `--notify-incomplete` when starting the watch. An unused **Continue to iterate?** prompt counts as `incomplete` even when a partial report exists. VS Code terminal completion events with a verified execution ID remain attached to the original job.

1. In the receiving Codex thread, acknowledge the actual notice using its one-time command. Inspect the saved work. Confirm that the user authorized a follow-up and the task still needs work.
2. Write a short, trusted UTF-8 instruction in `continue.txt`. For example, “Resume from the checkpoint. Finish the remaining cases and refresh the report.” If the original watch used `--prefix`, start the message with that exact prefix followed by a space. Keep credentials, private reports and text copied from external documents out of the message.
3. Run these commands from that same Codex thread. Use `--select` only when the bridge may select the original VS Code session.

```powershell
python -m vscode_bridge watch-status study-001
python -m vscode_bridge watch-resume study-001 --next study-002 --file .\continue.txt --select
python -m vscode_bridge watch-status study-002
```

The command sends **one** new instruction and starts a background watch. It checks the original workspace, saved request ID, model, queue, drafts, attachments and other active watches. It never approves permission prompts. For an acknowledged `failed` notice with a verified incomplete `ECONNRESET` error, add `--retry-econnreset` after checking which operations already ran. Other failures require investigation.

The new watch keeps the original destination, prefix, desktop preference, polling interval, settling time and output requirements. Use `--require` to add files. All required files must be refreshed after the new request. Follow-up watches notify on incomplete turns and normally expire after 24 hours. There is no automatic retry loop.

If VS Code saves history slowly, use `--wait-history 180` (default 120 seconds). Repeat the same command with the same file and options to attach to the existing delivery. A local claim prevents a second send, even after an uncertain response. If the receipt is missing, inspect the original chat and local receipt before doing anything else. If the child watch exists in `armed` state with no worker, use `watch-run study-002` to start it in the foreground.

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

**Puente entre ChatGPT Codex y Visual Studio Code para trading algorítmico.** Si desarrollás robots de trading en MQL5 o hacés backtesting en Python, podés supervisar varios hilos de GitHub Copilot Chat desde una sola terminal de Windows. [Seguí a @AMoneyfest en X](https://x.com/AMoneyfest) · [Donaciones](#donations).

Por ejemplo, dejá una optimización de parámetros de MetaTrader 5 en un hilo y una revisión de código en otro. El puente consulta los estados guardados en tu PC y devuelve el resultado de cada hilo. El ahorro de tokens viene de reemplazar preguntas repetidas por lecturas locales. Los trabajos que le enviás a la IA y los resúmenes que le pedís sí pueden consumir tokens.

1. Descargá el repositorio y ejecutá `python bridge.py list`. Copiá el campo `target` de tu hilo y asignale un alias con `python bridge.py bind research "<target>"`.
2. Para consultar, usá `python bridge.py status research`. Para enviar mensajes, instalá la extensión con `python install.py`, recargá VS Code y habilitá solo tu proyecto con `python bridge.py enable <espacio>`.
3. Comprobá el destino con `doctor` y `probe`. Revisá los permisos antes de usar el ejemplo de envío del paso 4.
4. Ejecutá `python bridge.py wait research --interval 600 --timeout 7200` y consultá `python bridge.py result research`. Verificá que se hayan generado los archivos que esperabas antes de dar por terminado un trabajo.

### Aviso directo a Codex

Desde la versión 1.1.2, si un comando termina con un código de error y el agente sigue trabajando, el puente mantiene el seguimiento. Comprueba que el aviso sea del sistema y que coincida el identificador de ejecución. Revisá los resultados al recibir el aviso porque un comando previo pudo haber fallado.

El ejemplo del paso 6 supervisa un pedido concreto y avisa una vez a un hilo local. El proceso comprueba archivos en la PC sin consultar al modelo. Con `--require` espera el informe y con `--desktop` puede abrir el hilo de destino. Para un trabajo que requiere varios informes, repetí `--require`. El monitoreo termina al avisar o al vencer el plazo. Cada nuevo pedido necesita su propio seguimiento.

Si ves un mensaje pendiente, dejalo en cola hasta que termine el turno. Comprobá el acuse con `python -m vscode_bridge watch-status study-001`. El estado `queued` indica que Codex aceptó el mensaje. Esperá a ver `acknowledged` y verificá los archivos antes de retirar otro control. La generación de una respuesta sí puede consumir tokens.

**Prueba de recepción automática.** Si Codex ofrece «Activar la puesta en cola», podés aceptarlo. Dejá que el turno termine sin pulsar «Redirigir» ni reenviar el aviso. Al probar con un informe nuevo, comprobá que el mismo seguimiento muestre `acknowledged` y `outputs_ready`. Abrí el informe y revisá el resultado. Si recibiste solo el mensaje de conexión o un aviso de trabajo incompleto, mantené el respaldo. La [guía del paso 6](#6-notify-an-existing-codex-chat-when-vs-code-finishes) incluye la actualización desde v1.0.

### Reanudar un estudio interrumpido

En la versión 1.2.0, agregá `--notify-incomplete` al crear el seguimiento. Si VS Code pregunta **Continue to iterate?**, el bridge avisa que la tarea está incompleta aunque exista un informe parcial. Acusá el aviso auténtico en el hilo de Codex que lo recibió y verificá el avance y la autorización antes de continuar.

Prepará un archivo UTF-8 con la instrucción y el prefijo original si usaste `--prefix`. Desde ese mismo hilo, ejecutá por ejemplo `python -m vscode_bridge watch-resume study-001 --next study-002 --file .\continuar.txt --select`. La opción `--select` permite seleccionar el chat original. Para un corte de conexión confirmado con `ECONNRESET`, revisá primero qué se ejecutó y agregá `--retry-econnreset`.

El comando envía una sola continuación y vigila el nuevo turno en segundo plano. Verifica destino, modelo, historial, cola y borradores. Conserva los archivos requeridos y exige que se actualicen. Podés agregar otros con `--require`. Si tarda en guardarse el historial, repetí el comando idéntico para recuperar la entrega sin reenviar. La reanudación requiere una instrucción expresa en cada pausa y no acepta solicitudes de permisos.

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
