// Exercise actual render functions with minimal DOM doubles, without executing payloads.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('juicevault/web_assets.py', 'utf8');
const escapeSource = source.match(/function escapeHtml\(str\) \{[\s\S]*?\n    \}/)[0];
const start = source.indexOf('    function renderJuiceVaultPlaylists()');
const end = source.indexOf('    async function playUserLikes(', start);
const buttons = [];
const container = {
  innerHTML: '',
  querySelectorAll(selector) {
    if(selector === '[data-browse-playlist]') return [];
    assert.equal(selector, '[data-playlist-index]');
    return [...this.innerHTML.matchAll(/data-playlist-index="(\d+)"/g)].map(match => {
      const button = {dataset: {playlistIndex: match[1]}, addEventListener(type, callback) {
        assert.equal(type, 'click'); this.click = callback;
      }};
      buttons.push(button);
      return button;
    });
  }
};
const malicious = "');marker=true;//<img src=x onerror=marker=true>";
const called = [];
const context = {
  marker: false, userLikesCache: [],
  userPlaylistsCache: [{name: malicious}, {id: 'valid-id', name: 'Normal playlist'}],
  document: {getElementById: () => container},
  playJuiceVaultCustomPlaylist: (...args) => called.push(args),
};
vm.createContext(context);
vm.runInContext(escapeSource + '\n' + source.slice(start, end), context);
vm.runInContext('renderJuiceVaultPlaylists()', context);
assert.equal(buttons.length, 2);
assert.ok(!container.innerHTML.includes('<img src=x'));
assert.ok(!container.innerHTML.includes('onclick="playJuiceVaultCustomPlaylist'));
buttons[0].click(); buttons[1].click();
assert.equal(context.marker, false);
assert.equal(called[0][0], malicious);
assert.equal(called[1][0], 'valid-id');
console.log('PASS: malicious playlist metadata remains data; normal playlist buttons still work');

const headerStart = source.indexOf('    function apiHeaders(');
const headerEnd = source.indexOf('    let currentState', headerStart);
context.localStorage = { getItem: key => key === 'jv_account_token' ? 'account-only' : 'remote-only' };
context.currentGuildId = '123';
vm.runInContext(source.slice(headerStart, headerEnd), context);
const headers = vm.runInContext('apiHeaders()', context);
assert.equal(headers['X-JuiceVault-Account-Token'], 'account-only');
assert.equal(headers['X-Guild-ID'], '123');
assert.ok(!JSON.stringify(headers).includes('remote-only'));
console.log('PASS: account and remote credentials remain separate');

// Syntax-check the HTML emitted by Python when an extracted artifact is supplied.
if (process.argv[2]) {
  const html = fs.readFileSync(process.argv[2], 'utf8');
  let count = 0;
  for (const match of html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)) {
    new vm.Script(match[1]);
    count++;
  }
  assert.ok(count > 0);
  console.log(`PASS: ${count} emitted inline script blocks parse`);
}
