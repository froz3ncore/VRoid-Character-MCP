// Profile and filesystem guard for the disposable VRoid copy.
//
// This process must behave as if %USERPROFILE% were the lab directory and as if
// nothing outside that directory existed. VRoid, Unity and the platform layer
// all resolve absolute paths early and cache them, so the guard works at the
// Win32 boundary instead of in managed code.
//
// Three rules decide every call:
//   1. paths under the machine profile are remapped into the lab profile;
//   2. writes, renames, deletes and copies that still point outside the lab are
//      sent to a non-existent placeholder so the call fails cleanly;
//   3. anything that could escape the copy (a child process, a model file read
//      from the real profile, the VRoid registry hive) is refused and reported.
//
// This is a process-local guard, not an operating-system sandbox: it protects
// the user's own installation from being touched by mistake, nothing more.

'use strict';

const probe = PROBE;
const sep = '\\';

function toComparable(value) {
    return value.replace(/^\\\\\?\\/, '').replace(/\//g, sep).toLowerCase();
}

const labRoot = toComparable(probe.root);
const profileRoot = toComparable(probe.originalProfile);
const deniedPath = probe.root + sep + 'blocked-outside-workspace' + sep + 'denied';
const keptHooks = [];
const reported = new Set();

function inLab(value) {
    const comparable = toComparable(value);
    return comparable === labRoot || comparable.startsWith(labRoot + sep);
}

// Unity caches %USERPROFILE% before the managed layer starts. Anything that
// still refers to the machine profile is served from the lab profile instead.
function remapProfile(value) {
    if (!value) return value;
    const plain = value.replace(/^\\\\\?\\/, '').replace(/\//g, sep);
    if (inLab(plain)) return plain;
    const comparable = toComparable(plain);
    if (comparable === profileRoot || comparable.startsWith(profileRoot + sep)) {
        return probe.root + sep + 'profile' + plain.slice(probe.originalProfile.length);
    }
    return plain;
}

function report(kind, path) {
    const key = kind + '|' + path;
    if (reported.has(key)) return;
    reported.add(key);
    send({ kind: kind, path: path });
}

function isDevicePath(value) {
    return value.startsWith('\\\\.\\');
}

function replaceArgument(context, args, index, value) {
    context.allocated = context.allocated || [];
    const buffer = Memory.allocUtf16String(value);
    context.allocated.push(buffer);
    args[index] = buffer;
}

function readArgument(args, index) {
    return args[index].isNull() ? '' : args[index].readUtf16String();
}

// A path is remapped first and then judged: a location that only looked outside
// the lab because of the profile prefix is not a violation.
function guardPathArgument(context, args, index, options) {
    const original = readArgument(args, index);
    let value = remapProfile(original);
    if (value !== original) replaceArgument(context, args, index, value);
    if (!value || inLab(value) || isDevicePath(value)) return value;
    if (options.blockExternalModel && /\.vroid(?:$|[.\\])/i.test(value)) {
        report('blocked-external-model', value);
        replaceArgument(context, args, index, deniedPath);
        return deniedPath;
    }
    if (options.blockWrites) {
        report('redirected-outside-write', value);
        replaceArgument(context, args, index, deniedPath);
        return deniedPath;
    }
    return value;
}

const kernel32 = Process.getModuleByName('kernel32.dll');
const fileApi = Process.findModuleByName('kernelbase.dll') || kernel32;
const fileExport = name => fileApi.findExportByName(name) || kernel32.findExportByName(name);

// ---------------------------------------------------------------- child spawn
// A relaunch or helper process would escape this guard, and this copy never
// needs one. Replace instead of attach: the call must fail, not succeed quietly.
const processAddresses = new Set();
for (const module of [kernel32, fileApi]) for (const name of ['CreateProcessW', 'CreateProcessA']) {
    const address = module.findExportByName(name);
    if (!address) continue;
    if (processAddresses.has(address.toString())) continue;
    processAddresses.add(address.toString());
    const refusal = new NativeCallback(function () {
        this.lastError = 5;
        report('blocked-child-process', name);
        return 0;
    }, 'bool', ['pointer', 'pointer', 'pointer', 'pointer', 'bool', 'uint32',
                'pointer', 'pointer', 'pointer', 'pointer']);
    keptHooks.push(refusal);
    Interceptor.replace(address, refusal);
}

// --------------------------------------------------------------- file writes
// CreateFileW carries the access mask and the disposition, so intent has to be
// read from the arguments rather than assumed from the API name.
for (const [name, dispositionIndex] of [['CreateFileW', 4], ['CreateFile2', 3]]) {
    const createFile = fileExport(name);
    if (!createFile) continue;
    keptHooks.push(Interceptor.attach(createFile, {
        onEnter(args) {
            const original = readArgument(args, 0);
            const mapped = remapProfile(original);
            if (mapped !== original) replaceArgument(this, args, 0, mapped);
            if (!mapped || inLab(mapped) || isDevicePath(mapped)) return;
            const requestsWrite = (args[1].toUInt32() & 0x400d0116) !== 0;
            const creates = args[dispositionIndex].toUInt32() !== 3;
            if (requestsWrite || creates || /\.vroid(?:$|[.\\])/i.test(mapped)) {
                report(requestsWrite || creates ? 'redirected-outside-write' : 'blocked-external-model', mapped);
                replaceArgument(this, args, 0, deniedPath);
            }
        }
    }));
}

for (const name of ['DeleteFileW', 'CreateDirectoryW', 'RemoveDirectoryW', 'SetFileAttributesW']) {
    const address = fileExport(name);
    if (!address) continue;
    keptHooks.push(Interceptor.attach(address, {
        onEnter(args) {
            guardPathArgument(this, args, 0, { blockWrites: true });
        }
    }));
}

const mkdirEx = fileExport('CreateDirectoryExW');
if (mkdirEx) keptHooks.push(Interceptor.attach(mkdirEx, {onEnter(args) {
    guardPathArgument(this, args, 0, {blockWrites: false});
    guardPathArgument(this, args, 1, {blockWrites: true});
}}));

const renameApis = ['MoveFileW', 'MoveFileExW', 'MoveFileWithProgressW', 'ReplaceFileW'];
for (const name of renameApis) {
    const address = fileExport(name);
    if (!address) continue;
    keptHooks.push(Interceptor.attach(address, {
        onEnter(args) {
            guardPathArgument(this, args, 0, { blockWrites: true });
            guardPathArgument(this, args, 1, { blockWrites: true });
            if (name === 'ReplaceFileW') guardPathArgument(this, args, 2, { blockWrites: true });
        }
    }));
}

// ------------------------------------------------ profile redirection (reads)
// Reads are not violations, but they must not see the machine profile either:
// a cached absolute path would otherwise load the user's own files.
for (const name of ['GetFileAttributesW', 'GetFileAttributesExW', 'FindFirstFileW', 'FindFirstFileExW']) {
    const address = fileExport(name);
    if (!address) continue;
    keptHooks.push(Interceptor.attach(address, {
        onEnter(args) {
            if (args[0].isNull()) return;
            const original = readArgument(args, 0);
            const mapped = remapProfile(original);
            if (mapped !== original) replaceArgument(this, args, 0, mapped);
        }
    }));
}

// XRoid import copies the converted base and the wearables through CopyFile*,
// which never passes through CreateFileW; the destination is enforced here.
for (const name of ['CopyFileW', 'CopyFileExW', 'CopyFile2']) {
    const address = fileExport(name);
    if (!address) continue;
    keptHooks.push(Interceptor.attach(address, {
        onEnter(args) {
            const source = readArgument(args, 0);
            const mappedSource = remapProfile(source);
            if (mappedSource !== source) replaceArgument(this, args, 0, mappedSource);
            const destination = readArgument(args, 1);
            const mappedDestination = remapProfile(destination);
            if (mappedDestination !== destination) replaceArgument(this, args, 1, mappedDestination);
            if (!inLab(mappedDestination) && !isDevicePath(mappedDestination)) {
                report('blocked-outside-copy', mappedDestination);
                replaceArgument(this, args, 1, deniedPath);
            }
        }
    }));
}

// ---------------------------------------------------------- known folders
// Shell lookups return a fresh string; the guard has to replace the allocation,
// not the argument, and release the original with the same allocator.
// Under low-integrity tokens SHGetKnownFolderPath/SHGetFolderPathW can fail or
// return an empty path for AppData/LocalLow, leaving Unity's persistentDataPath
// empty and breaking VRoid saves ("temporaryFileDirectory is not rooted").
// Map the core profile folders directly into the lab profile as a fallback.
const labProfileRoot = probe.root + sep + 'profile';
const KNOWN_FOLDER_GUIDS = {
    'A520A1A4-1780-4FF6-BD18-167343C5AF16': labProfileRoot + sep + 'AppData' + sep + 'LocalLow',
    'F1B32785-6FBA-4FCF-9D55-7B8E7F157091': labProfileRoot + sep + 'AppData' + sep + 'Local',
    '3EB685DB-65F9-4CF6-A03A-E3EF65729F3D': labProfileRoot + sep + 'AppData' + sep + 'Roaming',
    'FDD39AD0-238F-46AF-ADB4-6C85480369C7': labProfileRoot + sep + 'Documents',
    '5E6C858F-0E22-4760-9AFE-EA3317B67173': labProfileRoot,
};
const CSIDL_FOLDERS = {
    0x001C: labProfileRoot + sep + 'AppData' + sep + 'Local',
    0x001A: labProfileRoot + sep + 'AppData' + sep + 'Roaming',
    0x0005: labProfileRoot + sep + 'Documents',
    0x0028: labProfileRoot,
};

function readGuid(pointer) {
    if (!pointer || pointer.isNull()) return null;
    const hex = (value, width) => (value >>> 0).toString(16).toUpperCase().padStart(width, '0');
    const bytes = [];
    for (let i = 0; i < 8; i++) bytes.push(hex(pointer.add(8 + i).readU8(), 2));
    return hex(pointer.readU32(), 8) + '-' + hex(pointer.add(4).readU16(), 4) + '-'
        + hex(pointer.add(6).readU16(), 4) + '-' + bytes.slice(0, 2).join('') + '-' + bytes.slice(2).join('');
}

const shell32 = Module.load('shell32.dll');
const windowsStorage = Module.load('windows.storage.dll');
const ole32 = Module.load('ole32.dll');
const allocate = new NativeFunction(ole32.getExportByName('CoTaskMemAlloc'), 'pointer', ['size_t']);
const release = new NativeFunction(ole32.getExportByName('CoTaskMemFree'), 'void', ['pointer']);

function writeAllocated(outSlot, value) {
    const replacement = allocate((value.length + 1) * 2);
    replacement.writeUtf16String(value);
    outSlot.writePointer(replacement);
}

// CoTaskMemAlloc'd result: swap the pointer and free the original allocation.
function adoptAllocated(outSlot, fallback) {
    const previous = outSlot.readPointer();
    if (previous.isNull()) {
        if (!fallback) return false;
        writeAllocated(outSlot, fallback);
        report('isolated-known-folder-fallback', fallback);
        return true;
    }
    const before = previous.readUtf16String();
    const after = before ? remapProfile(before) : (fallback || '');
    if (!after || after === before) return false;
    writeAllocated(outSlot, after);
    release(previous);
    report(before ? 'isolated-known-folder' : 'isolated-known-folder-fallback', after);
    return true;
}

// Caller-owned fixed buffer: overwrite in place, but only while it still fits
// the MAX_PATH buffer the older API promises.
function adoptInPlace(outSlot, fallback) {
    const before = outSlot.readUtf16String();
    const after = before ? remapProfile(before) : (fallback || '');
    const fitsPathBuffer = after.length > 0 && after.length < 260;
    if (!fitsPathBuffer || after === before) return false;
    outSlot.writeUtf16String(after);
    report(before ? 'isolated-folder' : 'isolated-folder-fallback', after);
    return true;
}

const knownFolderCalls = [
    {
        exportName: 'SHGetKnownFolderPath', slotIndex: 3,
        fallback(args) { return KNOWN_FOLDER_GUIDS[readGuid(args[0])] || null; },
        adopt: adoptAllocated,
        recover(outSlot, fallback) {
            if (!fallback) return false;
            writeAllocated(outSlot, fallback);
            report('isolated-known-folder-fallback', fallback);
            return true;
        },
    },
    {
        exportName: 'SHGetFolderPathW', slotIndex: 4,
        fallback(args) { return CSIDL_FOLDERS[args[1].toInt32() & 0xFF] || null; },
        adopt: adoptInPlace,
        recover(outSlot, fallback) {
            if (!fallback || fallback.length >= 260) return false;
            outSlot.writeUtf16String(fallback);
            report('isolated-folder-fallback', fallback);
            return true;
        },
    },
];
for (const call of knownFolderCalls) {
    const addresses = new Set();
    for (const module of [shell32, windowsStorage, fileApi, kernel32]) {
    const address = module.findExportByName(call.exportName);
    if (!address || addresses.has(address.toString())) continue;
    addresses.add(address.toString());
    keptHooks.push(Interceptor.attach(address, {
        onEnter(args) {
            this.outSlot = args[call.slotIndex];
            this.fallback = call.fallback(args);
        },
        onLeave(retval) {
            if (this.outSlot.isNull()) return;
            const failed = retval.toInt32() !== 0;
            if (failed) {
                if (call.recover(this.outSlot, this.fallback)) retval.replace(ptr(0));
                return;
            }
            call.adopt(this.outSlot, this.fallback);
        },
    }));
    }
}

// ------------------------------------------------------------------ registry
// VRoid keeps its settings under one hive. Giving this process its own key
// means the real installation keeps its own preferences untouched.
const advapi32 = Module.load('advapi32.dll');
keptHooks.push(...installCopyRegistryGuard({modules: [advapi32, fileApi],
    registryKey: probe.registryKey, report, replaceArgument}));
globalThis.copyProtocolIsolated = true;

// Compatibility surface for modules that are not rewritten yet. `wear.js`
// remaps the XRoid save cache itself and addresses the old guard helpers by
// name; these aliases keep that call working until wear.js is replaced. Delete
// them together with that call site.
const norm = toComparable;
const within = inLab;
const remapFolder = remapProfile;

// --------------------------------------------------------------- entry check
if (toComparable(Process.mainModule.path) !== toComparable(probe.exe)
    || probe.excludedPids.indexOf(Process.id) !== -1) {
    throw new Error('This agent attaches only to the disposable VRoid copy it was started for');
}

send({ kind: 'isolation-ready', pid: Process.id, executable: Process.mainModule.path,
       protocol_registry_isolated: true });
