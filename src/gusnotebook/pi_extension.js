// Explicitly loaded by the embedded Pi terminal, outside the user's project.
import {execFile} from 'node:child_process';

function notebookContext(payload) {
  return new Promise((resolve, reject) => {
    const child = execFile('/bin/sh', [process.env.GUSNB_PI_HOOK],
      {timeout: 10000, maxBuffer: 2 * 1024 * 1024}, (err, output) => {
        if (err) return reject(err);
        try { resolve(JSON.parse(output).hookSpecificOutput.additionalContext); }
        catch (error) { reject(error); }
      });
    child.stdin.on('error', reject);
    child.stdin.end(JSON.stringify(payload));
  });
}

export default function (pi) {
  const {pi_base_url, pi_model, pi_context_window} = JSON.parse(process.env.GUSNB_PI_CONFIG);
  pi.registerProvider('gus-local', {
    baseUrl: pi_base_url, api: 'openai-completions', apiKey: '$GUSNB_PI_KEY',
    models: [{
      id: pi_model, name: pi_model, input: ['text'], reasoning: false,
      contextWindow: pi_context_window, maxTokens: Math.min(4096, Math.floor(pi_context_window / 4)),
      cost: {input: 0, output: 0, cacheRead: 0, cacheWrite: 0},
      compat: {supportsStore: false, supportsDeveloperRole: false, maxTokensField: 'max_tokens'},
    }],
  });

  // Pi accepts typing before it accepts Enter. Signal the terminal once the
  // interactive session has installed its submission handler.
  pi.on('session_start', () => {
    if (process.stdout.isTTY) process.stdout.write('\x1b]777;gusnotebook;pi-ready\x07');
  });

  // Retries and queued prompts can follow agent_end. Wait for the final idle event.
  pi.on('agent_settled', () => {
    const child = execFile('/bin/sh', [process.env.GUSNB_PI_HOOK, 'finish'], {timeout: 3000}, () => {});
    child.stdin.on('error', () => {});
    child.stdin.end('{}');
  });

  pi.on('before_agent_start', async (event, ctx) => {
    if (event.messageType !== 'user') return;
    const context = await notebookContext({
      prompt: event.prompt, session_id: ctx.sessionManager.getSessionId(), cwd: ctx.cwd,
    });
    return {systemPrompt: event.systemPrompt + '\n\n' + context};
  });
}
