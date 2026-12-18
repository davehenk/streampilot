const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../streampilot/server.py'), 'utf8');

test('session timestamps and date headings use browser local time', () => {
    const section = source.split('    def logs_ui(self, msg=None):')[1]
        .split('    def log_download_csv(')[0];
    const script = section.match(/<script>\s*(\(function\(\)\{\{[\s\S]*?\}\}\)\(\);)\s*<\/script>/)[1]
        .replaceAll('{{', '{').replaceAll('}}', '}').replaceAll('\\\\', '\\');
    const cells = ['2026-11-20T06:15:12', '2026-11-20T09:15:12',
        '2026-07-20T06:15:12', '', 'invalid'].map(value => ({
        textContent: '', getAttribute: () => value,
    }));
    const labels = [];
    const parentNode = {insertBefore: divider => labels.push(divider.child.child.textContent)};
    const rows = cells.slice(0, 3).map(cell => ({parentNode, querySelector: () => cell}));
    const document = {
        querySelectorAll: selector => selector === '.local-ts' ? cells :
            selector === '.session-row' ? rows : [],
        createElement: () => ({setAttribute() {}, appendChild(child) { this.child = child; }}),
    };
    const previousTimezone = process.env.TZ;
    process.env.TZ = 'America/Los_Angeles';
    try {
        vm.runInNewContext(script, {document, Date, URL});
    } finally {
        if (previousTimezone === undefined) delete process.env.TZ;
        else process.env.TZ = previousTimezone;
    }
    assert.deepEqual(cells.map(cell => cell.textContent), [
        '2026-11-19 22:15:12', '2026-11-20 01:15:12',
        '2026-07-19 23:15:12', '', 'Invalid timestamp',
    ]);
    assert.deepEqual(labels, ['2026-11-19', '2026-11-20', '2026-07-19']);
});

test('map divider supports keyboard and pointer resizing within limits', () => {
    const script = source.match(/<script>\s*(\(function\(\) \{\s*const panels = document\.getElementById\('sessionPanels'\);[\s\S]*?\}\)\(\);)\s*<\/script>/)[1];
    const handlers = {};
    let value = '50';
    let width;
    let events = 0;
    let captured = false;
    const panels = {
        style: {setProperty: (_, next) => { width = next; }},
        dispatchEvent: () => { events++; },
        getBoundingClientRect: () => ({left: 100, width: 1000}),
    };
    const divider = {
        addEventListener: (name, handler) => { handlers[name] = handler; },
        setAttribute: (_, next) => { value = next; },
        getAttribute: () => value,
        setPointerCapture: () => { captured = true; },
        hasPointerCapture: () => captured,
    };
    vm.runInNewContext(script, {
        document: {getElementById: id => id === 'sessionPanels' ? panels : divider},
        Event: class Event {},
    });
    handlers.keydown({key: 'ArrowRight', preventDefault() {}});
    assert.equal(width, '55%');
    handlers.pointerdown({button: 0, pointerId: 1, preventDefault() {}});
    handlers.pointermove({pointerId: 1, clientX: 1200});
    assert.equal(width, '75%');
    handlers.pointermove({pointerId: 1, clientX: 0});
    assert.equal(width, '25%');
    assert.equal(value, '25');
    assert.equal(events, 3);
});
