// Only the initiating tab can complete sign-in through the authenticated API.
(() => {
  const params = new URLSearchParams(location.search);
  history.replaceState(null, '', location.pathname);
  const state = params.get('state');
  if (!state || !/^[A-Za-z0-9_-]{43}$/.test(state)) return;
  const channel = new BroadcastChannel('connector-' + state);
  channel.onmessage = () => { channel.close(); window.close(); };
  channel.postMessage({state, redirect:location.href, code:params.get('code'),
                       iss:params.get('iss'), error:params.get('error')});
})();
