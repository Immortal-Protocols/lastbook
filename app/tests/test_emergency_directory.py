"""The guide directory's exact offline JS, with real country files and synthetic restricted rows."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'needs Node')
class EmergencyDirectory(unittest.TestCase):
    def test_directory_selection_and_fallback(self):
        tables = [json.loads(p.read_text(encoding='utf-8'))
                  for p in (ROOT / 'content/emergency').glob('*.json')]
        script = """
const assert = require('node:assert/strict');
const fs = require('node:fs');
require(process.argv[1]);
const tables = JSON.parse(fs.readFileSync(0, 'utf8'));
const E = globalThis.Emergency;
assert.equal(E.selected(tables, ''), null);
assert.equal(E.selected(tables, 'ZZ'), null);
assert.doesNotMatch(E.rows(null, 'ambulance'), /112|911|999/);
const chile = E.selected(tables, 'CL');
const netherlands = E.selected(tables, 'NL');
assert.deepEqual(E.primary(chile, 'ambulance').map(s => s.kind), ['ambulance']);
assert.deepEqual(E.primary(netherlands, 'ambulance').map(s => s.number), ['112']);
assert.deepEqual(E.primary(netherlands, 'general').map(s => s.kind), ['general']);
const restricted = {...chile.services[0], kind:'ambulance', area_whole_country:false, name:'<script>'};
const uncertain = {...restricted, area_whole_country:true, verified:'found_online'};
const directory = {...chile, services:[restricted, uncertain], general:null};
assert.deepEqual(E.primary(directory, 'ambulance'), []);
const rendered = E.rows(directory, 'ambulance');
assert.match(rendered, /Unverified number/);
assert.match(rendered, /&lt;script&gt;/);
assert.doesNotMatch(rendered, /<script>/);
const za = E.selected(tables, 'ZA');
if (za) {
  assert.deepEqual(E.primary(za, 'ambulance').map(s => s.number), ['10177', '112']);
  assert.match(E.rows(za, 'poison'), /0861 555 777/);
  assert.match(E.rows(za, 'fire'), /112/);
}
// A choice is explicit; it persists through another mount, never changes silently.
const values = {}, store = {get:(k,d)=>values[k] ?? d, set:(k,v)=>{values[k]=v}};
const select = {value:'', addEventListener:(_,f)=>{select.change=f}};
const body = {innerHTML:''};
const host = {innerHTML:'', querySelector:s=>s === 'select' ? select : body};
E.mount(host, tables, 'ambulance', store);
assert.match(body.innerHTML, /Choose the country/);
select.value = 'NL'; select.change();
assert.equal(values.emergencyCountry, 'NL');
assert.match(body.innerHTML, /112/);
E.mount(host, tables, 'fire', store);
assert.match(host.innerHTML, /value="NL" selected/);
"""
        result = subprocess.run([NODE, '-e', script, str(ROOT / 'web/emergency.js')],
                                input=json.dumps(tables), text=True, encoding='utf-8',
                                capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
