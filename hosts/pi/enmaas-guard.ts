// enmaas output guard for pi. Installed by enmaas install.sh: edits are overwritten.
//
// Pi has no hook file like Claude Code and Codex, so this extension does the
// same job. Before a tool call that can show file content, it describes the
// call in the shape the enmaas guard reads and runs the guard script. The
// policy itself lives in one place, enmaas_cli.containment, which the script
// loads.
//
// A call the guard denies is blocked with the guard's reason. A guard that
// cannot be run, times out or prints something unreadable also blocks the
// call: a read that was not checked must not go through.
//
// The script is the copy install.sh makes at
// $XDG_DATA_HOME/enmaas/guard/hooks/pre-tool-use.py, by default
// ~/.local/share/enmaas/guard/hooks/pre-tool-use.py. Set ENMAAS_GUARD_SCRIPT
// to use another one. To turn the guard off, run ./install.sh --uninstall, or
// remove this file and run /reload.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { isAbsolute, join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

// The hosts that register the guard as a hook give it five seconds.
const TIMEOUT_MS = 5000;

function guardScript(): string {
  const override = process.env.ENMAAS_GUARD_SCRIPT;
  if (override) return override;
  // Only an absolute XDG_DATA_HOME counts, as in install.sh.
  const xdg = process.env.XDG_DATA_HOME;
  const data = xdg && isAbsolute(xdg) ? xdg : join(homedir(), ".local", "share");
  return join(data, "enmaas", "guard", "hooks", "pre-tool-use.py");
}

type GuardCall = { tool_name: string; tool_input: Record<string, unknown> };

// The guard reads Claude Code's tool names and inputs. Tools that cannot show
// the content of a file are not checked.
function translate(toolName: string, input: any): GuardCall | null {
  switch (toolName) {
    case "read":
      return { tool_name: "Read", tool_input: { file_path: input?.path } };
    case "grep":
      // Pi's grep always prints the matching lines.
      return {
        tool_name: "Grep",
        tool_input: {
          pattern: input?.pattern,
          path: input?.path,
          glob: input?.glob,
          output_mode: "content",
        },
      };
    case "bash":
    // A background shell tool, where one is installed, takes a command too.
    case "bg_run":
      return { tool_name: "Bash", tool_input: { command: input?.command } };
    default:
      return null;
  }
}

// The reason to block the call, or null to allow it.
function runGuard(script: string, event: object): Promise<string | null> {
  return new Promise((resolve) => {
    // -I and -S, as the hosts run it: no environment variable and no site
    // directory can put other code on the guard's import path.
    const child = spawn("python3", ["-I", "-S", script], { stdio: ["pipe", "pipe", "pipe"] });
    let out = "";
    let settled = false;
    const finish = (reason: string | null) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(reason);
    };
    const timer = setTimeout(() => {
      child.kill("SIGKILL");
      finish("enmaas guard: timed out checking this tool call.");
    }, TIMEOUT_MS);
    child.stdout.on("data", (chunk) => (out += chunk));
    child.stdin.on("error", () => {});
    child.on("error", (error) => finish(`enmaas guard: could not run (${error.message}).`));
    child.on("close", (code) => {
      if (code !== 0) return finish(`enmaas guard: exited with code ${code}.`);
      if (!out.trim()) return finish(null);
      try {
        const decision = JSON.parse(out).hookSpecificOutput;
        finish(
          decision?.permissionDecision === "deny"
            ? (decision.permissionDecisionReason ?? "enmaas guard: denied.")
            : null,
        );
      } catch {
        finish("enmaas guard: unreadable guard output.");
      }
    });
    child.stdin.end(JSON.stringify(event));
  });
}

export default function (pi: ExtensionAPI) {
  const script = guardScript();
  if (!existsSync(script)) {
    pi.on("session_start", async (_event, ctx) => {
      ctx.ui.notify(
        `enmaas guard is not active: ${script} was not found. Run ./install.sh in a clone of enmaas-cli.`,
        "warning",
      );
    });
    return;
  }

  pi.on("tool_call", async (event, ctx) => {
    const call = translate(event.toolName, event.input);
    if (!call) return;
    const reason = await runGuard(script, {
      hook_event_name: "PreToolUse",
      cwd: ctx.cwd,
      ...call,
    });
    if (reason) return { block: true, reason };
  });
}
