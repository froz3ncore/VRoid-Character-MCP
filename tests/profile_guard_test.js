// Behavioral test for profile_guard.js known-folder low-integrity fallback and remapping.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict'), path = require('node:path');

const hooks = new Map();
const events = [];
const allocations = new Map();
const freed = new Set();
let nextAddr = 0x10000;

function makePtr(addr, buf = null) {
    if (buf) allocations.set(addr, buf);
    const p = {
        _addr: addr,
        isNull: () => addr === 0,
        toInt32: () => addr | 0,
        toUInt32: () => addr >>> 0,
        toString: () => '0x' + addr.toString(16),
        add: offset => makePtr(addr + offset),
        readPointer() { return makePtr(allocations.get(addr).ptr); },
        writePointer(val) { allocations.get(addr).ptr = val._addr; },
        readUtf16String() { return allocations.get(addr).str; },
        writeUtf16String(s) { allocations.get(addr).str = s; },
        readU32() { return allocations.get(addr).buf.readUInt32LE(0); },
        readU16() {
            const base = [...allocations.entries()].find(([k, v]) => v.buf && addr >= k && addr < k + v.buf.length);
            return base[1].buf.readUInt16LE(addr - base[0]);
        },
        readU8() {
            const base = [...allocations.entries()].find(([k, v]) => v.buf && addr >= k && addr < k + v.buf.length);
            return base[1].buf.readUInt8(addr - base[0]);
        },
    };
    return p;
}

function guidPtr(str) {
    const parts = str.split('-');
    const buf = Buffer.alloc(16);
    buf.writeUInt32LE(parseInt(parts[0], 16) >>> 0, 0);
    buf.writeUInt16LE(parseInt(parts[1], 16), 4);
    buf.writeUInt16LE(parseInt(parts[2], 16), 6);
    Buffer.from(parts[3] + parts[4], 'hex').copy(buf, 8);
    const addr = nextAddr; nextAddr += 32;
    return makePtr(addr, { buf });
}

const exportsMap = new Map();
for (const name of ['SHGetKnownFolderPath', 'SHGetFolderPathW', 'CoTaskMemAlloc', 'CoTaskMemFree']) {
    const addr = nextAddr; nextAddr += 16;
    exportsMap.set(name, makePtr(addr));
}
const fakeModule = {
    findExportByName: n => exportsMap.get(n) || null,
    getExportByName: n => { const e = exportsMap.get(n); if (!e) throw Error(n); return e; },
};

global.PROBE = {
    root: 'D:\\lab', exe: 'D:\\lab\\app\\VRoidStudio.exe',
    originalProfile: 'C:\\Users\\real', excludedPids: [], registryKey: 'Software\\Test',
};
global.Process = { id: 42, mainModule: { path: 'D:\\lab\\app\\VRoidStudio.exe' },
    getModuleByName: () => fakeModule, findModuleByName: () => fakeModule };
global.Module = { load: () => fakeModule };
global.Memory = { allocUtf16String: s => { const a = nextAddr; nextAddr += 16; return makePtr(a, { str: s }); } };
global.Interceptor = {
    attach(addr, cb) { hooks.set(addr.toString(), cb); return cb; },
    replace() {},
};
global.NativeCallback = function (fn) { return fn; };
global.NativeFunction = function (addr) {
    if (addr.toString() === exportsMap.get('CoTaskMemAlloc').toString()) {
        return () => { const a = nextAddr; nextAddr += 16; return makePtr(a, { str: '' }); };
    }
    if (addr.toString() === exportsMap.get('CoTaskMemFree').toString()) {
        return p => { freed.add(p._addr); };
    }
    return () => 0;
};
global.ptr = v => makePtr(v);
global.send = msg => events.push(msg);
global.installCopyRegistryGuard = () => [];

vm.runInThisContext(fs.readFileSync(path.join(__dirname, '../agent/profile_guard.js'), 'utf8'));

const kfHook = hooks.get(exportsMap.get('SHGetKnownFolderPath').toString());
const fpHook = hooks.get(exportsMap.get('SHGetFolderPathW').toString());
assert(kfHook && fpHook, 'known folder hooks installed');

// 1. Low-integrity failure on FOLDERID_LocalAppDataLow falls back to lab profile and returns S_OK.
{
    const slotAddr = nextAddr; nextAddr += 16;
    const slot = makePtr(slotAddr, { ptr: 0 });
    const ctx = {};
    const guid = guidPtr('A520A1A4-1780-4FF6-BD18-167343C5AF16');
    kfHook.onEnter.call(ctx, [guid, makePtr(0), makePtr(0), slot]);
    let replaced = null;
    kfHook.onLeave.call(ctx, { toInt32: () => -2147024891, replace: v => { replaced = v.toInt32(); } });
    assert.equal(replaced, 0);
    assert.equal(slot.readPointer().readUtf16String(), 'D:\\lab\\profile\\AppData\\LocalLow');
}

// 2. Unknown GUID failure is NOT fabricated.
{
    const slotAddr = nextAddr; nextAddr += 16;
    const slot = makePtr(slotAddr, { ptr: 0 });
    const ctx = {};
    const guid = guidPtr('11111111-2222-3333-4444-555555555555');
    kfHook.onEnter.call(ctx, [guid, makePtr(0), makePtr(0), slot]);
    let replaced = null;
    kfHook.onLeave.call(ctx, { toInt32: () => -2147024891, replace: v => { replaced = v.toInt32(); } });
    assert.equal(replaced, null);
    assert.equal(slot.readPointer().isNull(), true);
}

// 3. Normal success remaps original profile and frees original CoTaskMem allocation.
{
    const orig = Memory.allocUtf16String('C:\\Users\\real\\AppData\\LocalLow');
    const slotAddr = nextAddr; nextAddr += 16;
    const slot = makePtr(slotAddr, { ptr: orig._addr });
    const ctx = {};
    const guid = guidPtr('A520A1A4-1780-4FF6-BD18-167343C5AF16');
    kfHook.onEnter.call(ctx, [guid, makePtr(0), makePtr(0), slot]);
    kfHook.onLeave.call(ctx, { toInt32: () => 0, replace() { throw Error('should not replace S_OK'); } });
    assert.equal(slot.readPointer().readUtf16String(), 'D:\\lab\\profile\\AppData\\LocalLow');
    assert(freed.has(orig._addr));
}

// 4. SHGetFolderPathW low-integrity failure with CSIDL_LOCAL_APPDATA | CSIDL_FLAG_CREATE (0x801C) recovers.
{
    const bufAddr = nextAddr; nextAddr += 16;
    const buf = makePtr(bufAddr, { str: '' });
    const ctx = {};
    fpHook.onEnter.call(ctx, [makePtr(0), makePtr(0x801C), makePtr(0), makePtr(0), buf]);
    let replaced = null;
    fpHook.onLeave.call(ctx, { toInt32: () => -2147024891, replace: v => { replaced = v.toInt32(); } });
    assert.equal(replaced, 0);
    assert.equal(buf.readUtf16String(), 'D:\\lab\\profile\\AppData\\Local');
}

console.log('Profile guard known-folder remapping and low-integrity fallback passed');
