(() => {
  const list = document.getElementById('channel-list');
  const notice = document.getElementById('channel-status');
  if (!list || !notice) return;
  const updates = 'BroadcastChannel' in window ? new BroadcastChannel('archer-channels') : null;
  const platforms = ['Instagram', 'TikTok', 'YouTube'];
  function element(parent, tag, text, cls) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    parent.append(node);
    return node;
  }
  async function request(body) {
    const response = await fetch('/api/channels', body ? {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    } : {cache:'no-store'});
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Import nereușit.');
    return data;
  }
  async function act(platform, action) {
    list.querySelectorAll('button').forEach(button => button.disabled = true);
    notice.textContent = 'Se procesează cererea pentru ' + platform + '…';
    try {
      const data = await request({platform, action});
      if (data.url) {
        location.assign(data.url);
        return;
      }
      updates?.postMessage('changed');
      await render();
      notice.textContent = platform + (action === 'remove' ? ' · Asociere eliminată.' : ' · Date actualizate.');
    } catch (error) {
      notice.textContent = error.message;
    } finally {
      list.querySelectorAll('button').forEach(button => button.disabled = !!button.dataset.unavailable);
    }
  }
  async function render(data) {
    const {accounts, oauth: configuredPlatforms} = data || await request();
    list.replaceChildren();
    for (const platform of platforms) {
      const account = accounts[platform];
      const row = element(list, 'div', '', 'channel-row');
      const header = element(row, 'div', '', 'row');
      element(header, 'h3', platform + (account ? ' · ' + account.name : ''));
      const buttons = element(header, 'div', '', 'buttons');
      const label = (account ? 'Reautentificare ' : 'Autentificare ') + platform;
      const auth = element(buttons, 'button', label, 'primary');
      auth.onclick = () => act(platform, 'authorize');
      if (!configuredPlatforms.includes(platform)) {
        auth.disabled = true;
        auth.dataset.unavailable = 'true';
        element(row, 'small', 'Autentificarea ' + platform + ' nu este configurată încă.');
      }
      if (account) {
        element(buttons, 'button', 'Elimină').onclick = () => {
          if (confirm('Elimini asocierea și statisticile importate de pe ' + platform + '?')) act(platform, 'remove');
        };
        element(row, 'small', 'Importat la ' + new Date(account.updated * 1000).toLocaleString('ro-RO'));
        const stats = element(row, 'dl');
        for (const [title, value, period] of [
          [platform === 'YouTube' ? 'Abonați' : 'Urmăritori', account.audience, 'La momentul importului'],
          ['Vizualizări', account.views, account.viewLabel],
          ['Aprecieri', account.likes, account.likeLabel]
        ]) {
          const item = element(stats, 'div');
          element(item, 'dt', title);
          element(item, 'dd', value == null ? '—' : value.toLocaleString('ro-RO'));
          element(item, 'small', period);
        }
      }
    }
  }
  window.renderChannelAssociations = (data) => render(data).catch(error => notice.textContent = error.message);
  if (updates) updates.onmessage = () => render().catch(error => notice.textContent = error.message);
})();
