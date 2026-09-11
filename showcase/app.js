'use strict';
const $ = (selector) => document.querySelector(selector);
const names = ['Relay · Alice', 'Relay · Bob', 'e-NOMT · Collator', 'e-NOMT · Follower'];
const params = new URLSearchParams(location.search);
if (params.has('capture')) document.body.classList.add('capture');

function showScene(name) {
  if (!['network', 'finality', 'adversarial', 'recovery', 'live'].includes(name)) return;
  document.querySelectorAll('.scene').forEach(el => { el.hidden = el.id !== name; el.classList.toggle('active', el.id === name); });
  document.querySelectorAll('[data-scene]').forEach(el => el.setAttribute('aria-pressed', String(el.dataset.scene === name)));
  document.documentElement.dataset.scene = name;
  $('.stage-top .eyebrow').textContent = name === 'live' ? 'PARACHAIN 1000 / LIVE RPC OBSERVATION' : 'PARACHAIN 1000 / RECORDED QUALIFICATION';
}
document.querySelectorAll('[data-scene]').forEach(button => button.addEventListener('click', () => showScene(button.dataset.scene)));
window.showScene = showScene;
showScene(params.get('scene') || 'network');

const evidenceLinks = [
  ['Finalized transfer + proofs', 'network-result.json'],
  ['Eight PVF rejection cases', 'pvf-replay.json'],
  ['Clean restart', 'restart-clean.json'],
  ['Forced-crash recovery', 'restart-kill.json'],
  ['Stock relay secure mode', 'secure-mode.json'],
  ['Build + binary provenance', 'build-provenance.json'],
  ['Native backend tests', 'parachain-state-backend-tests.log'],
  ['PVF backend tests', 'parachain-pvf-backend-tests.log'],
  ['Relay RPC compatibility test', 'parachain-relay-rpc-tests.log'],
];
for (const [label, file] of evidenceLinks) {
  const a = document.createElement('a'); a.href = `evidence/${file}`; a.textContent = label;
  const arrow = document.createElement('span'); arrow.textContent = '↗'; a.append(arrow); $('#evidence-links').append(a);
}

const shortCases = ['Missing parent value', 'False absence claim', 'Forged raw value', 'Unsupported proof version', 'Wrong parent root · valid seal', 'Wrong relay storage root', 'Forged post-state root · valid seal', 'Truncated witness'];
for (const label of shortCases) {
  const row = document.createElement('div'), b = document.createElement('b'), status = document.createElement('span');
  b.textContent = label; status.textContent = 'REJECTED'; row.append(b, status); $('#rejections').append(row);
}

window.evidenceReady = false;
$('.verified').textContent = 'CHECKING EVIDENCE';
async function loadEvidence() {
  const response = await fetch('evidence.json', { cache: 'no-store' });
  if (!response.ok) throw new Error('Manifest unavailable');
  const data = await response.json(), q = data.qualification;
  if (!q.passed || q.tests.focused_passed !== 27 || q.pvf.malformed_cases_rejected !== 8 || q.relay.secure_validator_mode_count !== 2 || !q.restarts.every(r => r.passed && r.after.parachain_number >= r.minimum_new_height)) throw new Error('Qualification assertions failed');
  if (!crypto.subtle) throw new Error('Use localhost or HTTPS to verify file hashes');
  await Promise.all(data.sources.map(async source => {
    if (!/^evidence\/[a-z0-9-]+\.(json|log)$/.test(source.file)) throw new Error('Invalid evidence path');
    const file = await fetch(source.file, { cache: 'no-store' });
    if (!file.ok) throw new Error(`Missing ${source.file}`);
    const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
    const hex = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
    if (hex !== source.sha256) throw new Error(`Hash mismatch: ${source.file}`);
  }));
  $('#transaction-hash').textContent = q.network.transaction_hash;
  $('#transfer-height').textContent = q.network.finalized_inclusion.parachain_number;
  $('#relay-height').textContent = q.network.finalized_inclusion.relay_finalized_number;
  $('.verified').textContent = '✓ EVIDENCE HASHES VERIFIED';
  $('.verified').title = 'All public evidence files match the manifest SHA-256 values. These local records are not third-party attestations.';
  window.evidenceReady = true;
  window.qualification = q;
}
loadEvidence().catch(error => {
  $('.verified').textContent = 'EVIDENCE CHECK FAILED'; $('.verified').style.color = '#ffadbb';
  $('#transaction-hash').textContent = error.message;
  document.documentElement.dataset.evidenceError = error.message;
});

function renderNodes(nodes) {
  $('#live-nodes').replaceChildren();
  $('#stage-live-nodes').replaceChildren();
  names.forEach((name, index) => {
    const node = nodes?.[index], box = document.createElement('div'); box.className = 'live-node';
    const label = document.createElement('span'), height = document.createElement('strong'), detail = document.createElement('small');
    label.textContent = name; height.textContent = node ? `#${node.best.toLocaleString()}` : '—';
    detail.textContent = node ? `Finalized #${node.finalized.toLocaleString()} · ${node.peers} peer${node.peers === 1 ? '' : 's'}${node.syncing ? ' · syncing' : ''}` : 'No current reading';
    box.append(label, height, detail); $('#stage-live-nodes').append(box.cloneNode(true)); $('#live-nodes').append(box);
  });
}
renderNodes();
let priorHead = null;
window.liveHistory = [];
async function pollLive() {
  try {
    const response = await fetch('/api/live', { cache: 'no-store', signal: AbortSignal.timeout(12000) });
    if (!response.ok) throw new Error('Network unavailable');
    const data = await response.json();
    if (!data.available || Date.now() - Date.parse(data.observed_utc) > 30000) throw new Error('No fresh observation');
    renderNodes(data.nodes);
    const progressed = priorHead !== null && data.relay_finalized_parachain.number > priorHead;
    $('#live-status').textContent = progressed ? '● CONNECTED · FINALITY ADVANCED' : '● CONNECTED · RPC RESPONDING';
    $('#live-status').classList.add('connected');
    $('#live-finality').textContent = `Relay-finalized parachain #${data.relay_finalized_parachain.number.toLocaleString()} · all four nodes agree at relay #${data.relay_finalized_parachain.relay_number.toLocaleString()}`;
    $('#live-time').textContent = `Observed ${new Date(data.observed_utc).toISOString().replace('T', ' ').replace('.000Z', ' UTC')}`;
    $('#live-time').dateTime = data.observed_utc;
    $('#stage-live-status').textContent = progressed ? '● FINALITY ADVANCED' : '● RPC CONNECTED';
    $('#stage-live-height').textContent = `#${data.relay_finalized_parachain.number.toLocaleString()}`;
    $('#stage-relay-height').textContent = `#${data.relay_finalized_parachain.relay_number.toLocaleString()}`;
    $('#stage-live-time').textContent = data.observed_utc.replace('T', ' ').replace('Z', ' UTC');
    $('#stage-live-hash').textContent = data.relay_finalized_parachain.hash;
    priorHead = data.relay_finalized_parachain.number;
    window.liveReading = data;
    if (window.liveHistory.at(-1)?.observed_utc !== data.observed_utc) window.liveHistory.push(data);
  } catch {
    renderNodes(); $('#live-status').textContent = 'OFFLINE · RECORDED EVIDENCE AVAILABLE';
    $('#live-status').classList.remove('connected'); $('#live-finality').textContent = 'Start the local showcase server with the network running to see current observations.';
    $('#live-time').textContent = ''; window.liveReading = null; priorHead = null;
    $('#stage-live-status').textContent = 'OFFLINE'; $('#stage-live-height').textContent = '—';
    $('#stage-relay-height').textContent = '—'; $('#stage-live-time').textContent = 'No current observation'; $('#stage-live-hash').textContent = '—';
  }
}
let liveTimer;
window.startLive = () => { if (!liveTimer) { pollLive(); liveTimer = setInterval(pollLive, 6000); } };
if (!params.has('capture')) window.startLive();
fetch('commits.json').then(r => r.ok ? r.json() : null).then(data => {
  if (!data) return;
  $('#source-commits').textContent = data.repositories.map(r => `${r.label} · ${r.branch} · ${r.commit}`).join('\n');
  $('#source-commits').style.whiteSpace = 'pre-wrap';
}).catch(() => {});
