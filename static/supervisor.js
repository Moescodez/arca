(() => {
  const button = document.getElementById('supervisor-review-button');
  const message = document.getElementById('supervisor-review-message');
  if (!button || button.dataset.bound) return;
  button.dataset.bound = 'true';
  button.addEventListener('click', async () => {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    message.textContent = 'Reviewing saved evidence…';
    try {
      const response = await fetch('/api/research/supervisor/review', {
        method: 'POST', headers: {'X-Workspace-Request': '1'},
      });
      if (!response.ok) throw new Error(response.status === 409 ? 'A review is already running. Refresh to check it.' : `Review failed (${response.status}). Your previous saved review is preserved.`);
      const result = await response.json();
      message.textContent = `Review finished: ${result.status.replaceAll('_', ' ')} across ${result.ticker_count} tickers.`;
      location.reload();
    } catch (error) {
      message.textContent = error.message || 'Could not contact the supervisor.';
    } finally {
      button.disabled = false;
      button.removeAttribute('aria-busy');
    }
  });
})();
