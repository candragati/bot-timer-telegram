/**
 * GitHub push -> Telegram notifier (Cloudflare Worker).
 *
 * Same contract as the bot's Python webhook (timerbot/domain/github_webhook.py):
 * verify X-Hub-Signature-256 with GITHUB_WEBHOOK_SECRET, acknowledge ping and
 * other events, and forward a formatted `push` to Telegram using the same bot.
 *
 * Environment bindings (Worker secrets/vars, never hardcoded):
 *   GITHUB_WEBHOOK_SECRET  HMAC secret configured on the GitHub webhook
 *   TELEGRAM_BOT_TOKEN    token of the bot that sends the notification
 *   TELEGRAM_CHAT_ID      chat/user id that receives the notification
 */

const REQUIRED_HEADERS = [
  'X-GitHub-Hook-ID',
  'X-GitHub-Event',
  'X-GitHub-Delivery',
  'X-Hub-Signature-256',
];

function header(request, name) {
  return request.headers.get(name);
}

function missingHeaders(request) {
  return REQUIRED_HEADERS.filter((name) => !header(request, name));
}

function hex(buffer) {
  return [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

function timingSafeEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function verifySignature(secret, body, signature) {
  if (!secret || !signature) return false;
  const key = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const digest = await crypto.subtle.sign('HMAC', key, body);
  return timingSafeEqual(signature, `sha256=${hex(digest)}`);
}

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function href(url, text) {
  return `<a href="${escapeHtml(url)}">${escapeHtml(text)}</a>`;
}

export function formatPushMessage(payload) {
  const repo = payload.repository || {};
  const repoName = repo.name || '';
  const repoUrl = repo.html_url || '';
  const branch = String(payload.ref || '').split('/').pop();
  const before = String(payload.before || '').slice(0, 7);
  const after = String(payload.after || '').slice(0, 7);
  const commits = Array.isArray(payload.commits) ? payload.commits : [];
  const pusher = (payload.pusher && payload.pusher.name) || '';

  const header =
    `🔨 ${href(`${repoUrl}/compare/${before}...${after}`, `${commits.length} new commit${commits.length > 1 ? 's' : ''}`)}` +
    ` to ${href(repoUrl, repoName)}\n` +
    `<b>📁 Branch:</b> <code>${escapeHtml(branch)}</code>\n` +
    `<b>👤 Pushed by</b> ${href(`https://github.com/${pusher}`, pusher)}\n\n`;

  const grouped = new Map();
  for (const commit of commits) {
    const author = commit.author || {};
    const username = author.username || '';
    if (!grouped.has(username)) grouped.set(username, []);
    grouped.get(username).push({
      id: String(commit.id || '').slice(0, 7),
      url: commit.url || '',
      name: author.name || username,
      message: String(commit.message || '').split('\n')[0],
    });
  }

  const blocks = [];
  for (const [username, items] of grouped) {
    const lines = [`• <b>${href(`https://github.com/${username}`, items[0].name || username)}</b>`];
    for (const item of items) {
      lines.push(`  ${href(item.url, item.id)}: <code>${escapeHtml(item.message)}</code>`);
    }
    blocks.push(lines.join('\n') + '\n');
  }
  return header + blocks.join('\n');
}

async function sendTelegram(env, text) {
  const response = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      chat_id: env.TELEGRAM_CHAT_ID,
      text,
      parse_mode: 'HTML',
      disable_web_page_preview: true,
    }),
  });
  if (!response.ok) {
    throw new Error(`telegram ${response.status}: ${(await response.text()).slice(0, 200)}`);
  }
}

async function recordWebhook(env, info) {
  if (env.STATE) {
    try {
      await env.STATE.put('webhook:last', JSON.stringify(info));
    } catch {
      /* diagnostics only */
    }
  }
}

export async function handleRequest(request, env) {
  if (request.method !== 'POST') return new Response('method not allowed', { status: 405 });

  const missing = missingHeaders(request);
  const meta = {
    time: new Date().toISOString(),
    delivery: header(request, 'X-GitHub-Delivery'),
    event: header(request, 'X-GitHub-Event'),
    hook: header(request, 'X-GitHub-Hook-ID'),
  };
  if (missing.length) {
    await recordWebhook(env, { ...meta, outcome: 'missing headers' });
    return new Response(`missing headers: ${missing.join(', ')}`, { status: 400 });
  }

  const userAgent = header(request, 'User-Agent') || '';
  if (!userAgent.startsWith('GitHub-Hookshot/')) {
    await recordWebhook(env, { ...meta, outcome: `invalid user agent: ${userAgent.slice(0, 60)}` });
    return new Response('invalid user agent', { status: 400 });
  }

  if (!env.GITHUB_WEBHOOK_SECRET) {
    await recordWebhook(env, { ...meta, outcome: 'secret not configured' });
    return new Response('GITHUB_WEBHOOK_SECRET is not configured', { status: 400 });
  }

  const body = await request.arrayBuffer();
  if (!(await verifySignature(env.GITHUB_WEBHOOK_SECRET, body, header(request, 'X-Hub-Signature-256')))) {
    await recordWebhook(env, { ...meta, outcome: 'invalid signature' });
    return new Response('invalid signature', { status: 400 });
  }

  const event = header(request, 'X-GitHub-Event') || '';
  if (event === 'ping') {
    await recordWebhook(env, { ...meta, outcome: 'ping' });
    return new Response('pong', { status: 200 });
  }
  if (event !== 'push') {
    await recordWebhook(env, { ...meta, outcome: 'ignored' });
    return new Response(`ignored event: ${event}`, { status: 200 });
  }

  let payload;
  try {
    payload = JSON.parse(new TextDecoder().decode(body));
  } catch {
    return new Response('invalid JSON payload', { status: 400 });
  }

  if (!env.TELEGRAM_BOT_TOKEN || !env.TELEGRAM_CHAT_ID) {
    return new Response('TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID is not configured', { status: 503 });
  }

  try {
    await sendTelegram(env, formatPushMessage(payload));
  } catch (error) {
    await recordWebhook(env, { ...meta, outcome: `notify failed: ${error.message}` });
    return new Response(`notification failed: ${error.message}`, { status: 502 });
  }
  const repoFull = (payload.repository && payload.repository.full_name) || '';
  const branch = String(payload.ref || '').replace(/^refs\/heads\//, '');
  const head = String(payload.after || '');
  if (env.STATE && payload.deleted !== true && repoFull && branch && head) {
    // Keep the poller in sync: the cron check must not notify this push again.
    for (const key of [`last:${repoFull}:${branch}`, `last:${repoFull}:default`]) {
      try {
        const current = await env.STATE.get(key);
        if (current !== null) await env.STATE.put(key, head);
      } catch {
        /* best effort */
      }
    }
  }
  await recordWebhook(env, { ...meta, outcome: 'notified', repo: repoFull, ref: payload.ref });
  return new Response('success', { status: 200 });
}


/** Parse a GitHub commits Atom feed into [{sha, url, title, author, updated}]. */
export function parseCommitsAtom(xml) {
  const entries = [];
  for (const match of String(xml).matchAll(/<entry>([\s\S]*?)<\/entry>/g)) {
    const entry = match[1];
    const id = (entry.match(/<id>([^<]+)<\/id>/) || [])[1] || '';
    const sha = id.trim().split('/').pop();
    const url = (entry.match(/<link[^>]*href="([^"]+)"/) || [])[1] || '';
    const title = (entry.match(/<title>([\s\S]*?)<\/title>/) || [])[1] || '';
    const author = (entry.match(/<name>([^<]*)<\/name>/) || [])[1] || '';
    const updated = (entry.match(/<updated>([^<]+)<\/updated>/) || [])[1] || '';
    entries.push({
      sha,
      url,
      title: title.trim().replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>'),
      author,
      updated,
    });
  }
  return entries;
}

export function formatAtomPush(repo, branch, commits) {
  const lines = [
    `🔨 <b>${commits.length} new commit${commits.length > 1 ? 's' : ''}</b> to ` +
      `${href(`https://github.com/${repo}`, repo)}`,
    `<b>📁 Branch:</b> <code>${escapeHtml(branch)}</code>`,
    '',
  ];
  for (const commit of commits.slice(0, 10)) {
    lines.push(`${href(commit.url, commit.sha.slice(0, 7))}: <code>${escapeHtml(commit.title)}</code>`);
  }
  return lines.join('\n');
}

/**
 * Cron poller: no repo-admin webhook needed. Reads the public Atom commit feed
 * (no API token, no unauthenticated API rate limit), keeps the last seen SHA in
 * KV STATE and notifies on new commits.
 */
export async function pollRepos(env) {
  const repos = String(env.GITHUB_REPOS || '').split(',').map((r) => r.trim()).filter(Boolean);
  if (!repos.length) return 'no GITHUB_REPOS configured';
  const branch = env.GITHUB_BRANCH || '';
  let notified = 0;
  for (const repo of repos) {
    const url = `https://github.com/${repo}/commits${branch ? '/' + branch : ''}.atom`;
    const response = await fetch(url, { headers: { 'User-Agent': 'github-webhook-notifier' } });
    if (!response.ok) continue;
    const commits = parseCommitsAtom(await response.text());
    if (!commits.length) continue;
    const latest = commits[0].sha;
    const key = `last:${repo}:${branch || 'default'}`;
    const seen = env.STATE ? await env.STATE.get(key) : null;
    if (!seen) {
      // First run: remember the head, never notify about history.
      if (env.STATE) await env.STATE.put(key, latest);
      continue;
    }
    if (seen === latest) continue;
    const fresh = [];
    for (const commit of commits) {
      if (commit.sha === seen) break;
      fresh.push(commit);
    }
    if (!fresh.length) fresh.push(commits[0]);
    await sendTelegram(env, formatAtomPush(repo, branch || 'default', fresh));
    if (env.STATE) await env.STATE.put(key, latest);
    notified += fresh.length;
  }
  return notified ? `notified ${notified}` : 'no new pushes';
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === 'GET' && url.pathname === '/api/poll') {
      const secret = url.searchParams.get('secret') || '';
      if (!env.GITHUB_WEBHOOK_SECRET || secret !== env.GITHUB_WEBHOOK_SECRET) {
        return new Response('forbidden', { status: 403 });
      }
      return new Response(await pollRepos(env), { status: 200 });
    }
    if (request.method === 'GET' && url.pathname === '/api/status') {
      const secret = url.searchParams.get('secret') || '';
      if (!env.GITHUB_WEBHOOK_SECRET || secret !== env.GITHUB_WEBHOOK_SECRET) {
        return new Response('forbidden', { status: 403 });
      }
      const lastWebhook = env.STATE ? await env.STATE.get('webhook:last') : null;
      const lastCommit = env.STATE
        ? await env.STATE.get(`last:${env.GITHUB_REPOS}:${env.GITHUB_BRANCH || 'default'}`)
        : null;
      return new Response(JSON.stringify({ lastWebhook, lastCommit }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return handleRequest(request, env);
  },

  async scheduled(_controller, env, ctx) {
    ctx.waitUntil(pollRepos(env));
  },
};
