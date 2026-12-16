// Explicitly loaded by the embedded Pi terminal, outside the user's project.
import {execFile} from 'node:child_process';
import {randomUUID} from 'node:crypto';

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

  // Sample public text only. Coalesce fast token streams, and never hold up
  // the model if the browser or notebook server is unavailable.
  let turn, timer, sending = false;
  let reply = '';
  const publicText = message => message.content.filter(part => part.type === 'text')
    .map(part => part.text).join('\n').slice(0, 12001);
  function scheduleUpdate() {
    if (!turn || !reply || timer || sending) return;
    timer = setTimeout(async () => {
      timer = null;
      const text = reply, id = turn;
      const {NB_URL, NB_TOKEN, NB_TERMINAL, NB_SESSION} = process.env;
      sending = true;
      try {
        await fetch(NB_URL + '/api/terminals/' + NB_TERMINAL + '/chat', {
          method:'POST', redirect:'error', signal:AbortSignal.timeout(1500),
          headers:{'Content-Type':'application/json', Authorization:'Bearer ' + NB_TOKEN,
            'X-Session-Id':NB_SESSION, 'X-Terminal-Id':NB_TERMINAL},
          body:JSON.stringify({turn_id:id, text}),
        });
      } catch (_) { /* The final message is also available in Pi's native log. */ }
      finally {
        sending = false;
        if (text !== reply || id !== turn) scheduleUpdate();
      }
    }, 100);
  }
  pi.on('message_update', event => {
    if (event.assistantMessageEvent.type !== 'text_delta') return;
    reply = publicText(event.message);
    scheduleUpdate();
  });
  pi.on('message_end', event => {
    if (event.message.role === 'assistant') reply = publicText(event.message);
  });

  // Retries and queued prompts can follow agent_end. Wait for the final idle event.
  pi.on('agent_settled', () => {
    const child = execFile('/bin/sh', [process.env.GUSNB_PI_HOOK, 'finish'], {timeout: 3000}, () => {});
    child.stdin.on('error', () => {});
    child.stdin.end(JSON.stringify({turn_id:turn, last_assistant_message:reply}));
    clearTimeout(timer);
    timer = turn = null;
    reply = '';
  });

  pi.on('before_agent_start', async (event, ctx) => {
    if (event.messageType !== 'user') return;
    turn = randomUUID();
    reply = '';
    const context = await notebookContext({
      prompt: event.prompt, session_id: ctx.sessionManager.getSessionId(), turn_id:turn, cwd: ctx.cwd,
    });
    return {systemPrompt: event.systemPrompt + '\n\n' + context};
  });
}
