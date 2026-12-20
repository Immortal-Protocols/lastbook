/* An offline directory, never a dialler. Country must be explicitly chosen. */
(function (root) {
  'use strict';
  const escape = value => String(value ?? '').replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

  function selected(tables, code) {
    return tables.find(table => table.code === code) || null;
  }

  function primary(table, kind) {
    // Don't promote a locally restricted or unverified service, or a different
    // kind of service as an emergency fallback. Keep it in the full directory.
    const eligible = s => s.verified === 'official' && s.area_whole_country === true && s.how.includes('call');
    const service = table.services.find(s => s.kind === kind && eligible(s));
    const general = table.services.find(s => s.number === table.general && eligible(s));
    return [...new Set([service, general].filter(Boolean))];
  }

  function row(s) {
    const sources = Array.isArray(s.source) ? s.source : [s.source];
    return `<li><b>${escape(s.name)} — <bdi>${escape(s.number)}</bdi></b>
      <div class="small">${escape(s.how.join(', '))}${s.works_from.length ? ' · ' + escape(s.works_from.join(', ')) : ''}</div>
      ${s.when ? '<div>' + escape(s.when) + '</div>' : ''}
      ${s.area ? '<div>' + escape(s.area) + '</div>' : s.area_whole_country !== true ? '<div class="small muted">Nationwide coverage not confirmed.</div>' : ''}
      <details><summary class="small">${s.verified === 'official' ? 'Official source checked' : 'Unverified number'} · ${escape(s.checked_on)}</summary>
      <div class="small" style="overflow-wrap:anywhere">${sources.map(escape).join('<br>')}</div></details></li>`;
  }

  function rows(table, kind) {
    if (!table) return '<p class="muted small">Choose the country you are in. No emergency number is assumed.</p>';
    const first = primary(table, kind), other = table.services.filter(s => !first.includes(s));
    return `${first.length ? '<ul>' + first.map(row).join('') + '</ul>' : '<p class="muted small">No verified nationwide option for this guide is listed. Check the directory below.</p>'}
      ${other.length ? '<details' + (first.length ? '' : ' open') + '><summary>See all numbers not shown above</summary><ul>' + other.map(row).join('') + '</ul></details>' : ''}`;
  }

  function mount(el, tables, kind, store) {
    if (!tables.length) {
      el.textContent = 'Emergency numbers are unavailable in this copy.';
      return;
    }
    const current = selected(tables, store.get('emergencyCountry', ''));
    el.innerHTML = `<h2>Emergency numbers</h2><label for="emergency-country">Country you are in</label>
      <select id="emergency-country"><option value="">Choose country</option>${tables.map(t =>
        `<option value="${escape(t.code)}"${t === current ? ' selected' : ''}>${escape(t.country)}</option>`).join('')}</select>
      <div class="emergency-rows" aria-live="polite"></div>`;
    const select = el.querySelector('select'), body = el.querySelector('.emergency-rows');
    const show = () => { body.innerHTML = rows(selected(tables, select.value), kind) };
    select.addEventListener('change', () => { store.set('emergencyCountry', select.value); show() });
    show();
  }

  root.Emergency = {selected, primary, rows, mount};
})(globalThis);
