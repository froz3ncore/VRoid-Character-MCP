// Exercise the composed domain adapter, rather than only its colour helper.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const path = require('node:path');
for (const file of ['color_state.js', 'parameters.js'])
    vm.runInThisContext(fs.readFileSync(path.join(__dirname, '../agent', file), 'utf8'));
class Collection extends Array { get handle() { return {isNull: () => false}; } }
const list = (...items) => new Collection(...items);
const object = (methods = {}, fields = {}) => ({
    handle: {isNull: () => false}, class: {name: 'Fixture'},
    method(name) { if (!methods[name]) throw Error('Missing method ' + name); return {invoke: methods[name]}; },
    tryMethod: name => methods[name] ? {invoke: methods[name]} : null,
    field(name) { if (!(name in fields)) throw Error('Missing field ' + name); return {value: fields[name]}; },
    tryField: name => name in fields ? {value: fields[name]} : null,
});
global.Il2Cpp = {Array: Collection};
global.retain = () => ({free() {}});
global.state = {frame: 1};
global.Memory = {alloc: () => ({value: null, writeFloat(v) {this.value = v;}})};
let number = 0;
const parameter = object({get_ModelValue: () => number, set_ModelValue: buffer => {number = buffer.value;}});
const engine = {};
const color = object({}, {r: .2, g: .3, b: .4, a: 1});
let availabilityRead = false;
const colorModel = object({
    get_TranslationKey: () => 'Native.LeftEye',
    GetIsAvailable: actual => {assert.equal(actual, engine); availabilityRead = true; return true;},
});
const sub = object({get_Color: () => color}, {_model: colorModel});
const selection = object({get_SubColorSelections: () => list(sub)});
const colorView = object({get_ColorSelections: () => list(selection)});
const group = object({get_TransferableGroupType: () => 'Native.FaceSkin'});
const collection = object({}, {_categoryColorSelections: object({get_Values: () => list(group)})});
const faceSelector = object({}, {_categoryColorSelectionCollection: collection});
let selections=0;
const hairSelector = object({set_SelectedCategory() {selections++;}});
let hairCategories=[object({get_TranslationKey: () => 'Native.HairSet'})];
const hair = object({get_HairSetColor: () => color});
const context = {token: 'fresh', engine, root: object({get_Resources: () => object(),
    get_ColorPalette: () => object(), get_HairEditor: () => hair})};
const api = createParameterApi({
    model: token => {assert(!token || token === 'fresh'); return context;},
    cls: () => ({alloc: () => colorView}), text: x => x,
    entries: () => [{p: parameter, canonical: 'height'}],
    details: () => ({id: 'body/WholeBody/002', type: 'float', editable: true, value: number, min: -1, max: 1}),
    parameterMetadata: () => ({}),
    selector: (_, area) => area === 'face' ? faceSelector : hairSelector,
    categories: () => hairCategories,
    invokeManaged: (o, name, args = []) => name === '.ctor' ? undefined : o.method(name).invoke(...args),
});
const colors = api.operations.list_parameters({expected_model: 'fresh', domain: 'colors'});
assert(availabilityRead);
assert.deepEqual(colors.parameters.map(p => p.id), ['colors/FaceSkin/LeftEye', 'colors/Hair/All']);
const written = api.operations.set_parameters({expected_model: 'fresh', domain: 'body',
    changes: [{id: 'body/WholeBody/002', value: .25}]});
assert(written.ok);
assert.equal(number, .25);
assert.equal(written.applied[0].after, .25);
console.log('Composed parameter adapter: colour enumeration and typed write passed');
hairCategories=['HairFront','HairBack'].map((part,i)=>object({get_TranslationKey:()=> 'Native.'+part},
    {_categoryModel:object({}, {transferableGroupType:'native-group-type-'+i})}));
const hairLeaves=list(...[0,1].map(i=>object({get_GroupId:()=> 'owner-'+i,get_Type:()=> 'exact-native-type-'+i})),
    object({get_GroupId:()=> 'unrelated',get_Type:()=> 'body-type'}));
context.context=object({GetActiveLeafTransferables:()=>object({get_Values:()=>hairLeaves}),
    GetActiveTransferableGroupInfo:id=>object({get_Type:()=> id==='unrelated'?'body-group':'native-group-type-'+id.slice(-1)})});
const selectedBefore=selections;
assert.deepEqual(api.hairGroupHelpers.hairCategoryBindings(context),[
    {category:'HairFront',types:['exact-native-type-0']},{category:'HairBack',types:['exact-native-type-1']}]);
assert.equal(selections,selectedBefore,'read-only category binding must not select an editor');
hairCategories.push(object({get_TranslationKey:()=> 'Native.HairAhoge'},
    {_categoryModel:object({}, {transferableGroupType:'absent-native-group'})}));
assert.deepEqual(api.hairGroupHelpers.hairCategoryBindings(context).at(-1),{category:'HairAhoge',types:[]});
const nativeHair={class:{field:()=>({value:['TransferableType.N00.HairFront','TransferableType.N00.HairAhoge']})}};
const nativeCategory=object({}, {_categoryModel:object({}, {transferableGroupType:'TransferableGroupType.N00.Level1.HairAhoge'})});
assert.equal(api.hairGroupHelpers.hairCategoryNativeType(nativeHair,nativeCategory,'HairAhoge',[]),'TransferableType.N00.HairAhoge');
assert.throws(()=>api.hairGroupHelpers.hairCategoryNativeType(nativeHair,nativeCategory,'HairBack',[]),/AMBIGUOUS/);
assert.throws(()=>api.hairGroupHelpers.hairCategoryNativeType(nativeHair,nativeCategory,'HairAhoge',['a','b']),/AMBIGUOUS/);
// VRoid 2.16 curve controls can omit get_CurveTemplates / SelectedCurveTemplateIndex.
{
    const pt = (x, y) => object({}, {x, y});
    const curveVal = (pts) => object({get_RawControlPoints: () => list(...pts.map(([x, y]) => pt(x, y)))});
    const curveWithTemplates = object({
        get_Label: () => 'Width curve',
        get_Curve: () => curveVal([[0, .2], [1, 0]]),
        get_CurveTemplates: () => list(object({get_Label: () => 'Default'})),
        get_SelectedCurveTemplateIndex: () => 0,
    });
    const curveWithoutTemplates = object({
        get_Label: () => 'Thickness curve',
        get_Curve: () => curveVal([[0, .5], [1, .1]]),
    });
    const paramGroup = object({
        get_TranslatedHeader: () => 'Thickness',
        get_ParameterItems: () => list(curveWithTemplates, curveWithoutTemplates),
    });
    const propVm = object({get_Groups: () => list(paramGroup)});
    const strandPath = object({get_TransferableId: () => 't1', get_HairGroupId: () => 'g1', get_HairStrandId: () => 's1'});
    const strandNode = object({
        get_HairStrandPath: () => strandPath,
        get_Children: () => list(),
        get_TranslatedDisplayName: () => 'Strand 1',
        get_IsVisible: () => true,
        get_IsEditable: () => true,
        get_IsGroupColorShown: () => false,
    });
    const design = object({
        get_HairGroups: () => list(strandNode),
        get_Mode: () => object({CreateProperty: () => propVm}),
        UpdateLists: () => undefined,
    });
    const hairModel2 = object({SetTransferableType: () => undefined});
    const hair2 = object({
        get_HairSetColor: () => color,
        get_Model: () => hairModel2,
        get_DesignEditor: () => design,
    });
    const cat2 = object({get_TranslationKey: () => 'Native.HairFront'},
        {_categoryModel: object({}, {transferableGroupType: 'native-group-type-front'})});
    const ctx2 = {
        token: 'curve216', engine,
        context: object({
            GetActiveLeafTransferables: () => object({get_Values: () => list(
                object({get_GroupId: () => 'owner-f', get_Type: () => 'TransferableType.N00.HairFront'}))}),
            GetActiveTransferableGroupInfo: () => object({get_Type: () => 'native-group-type-front'}),
        }),
        root: object({
            get_Resources: () => object(),
            get_ColorPalette: () => object(),
            get_HairEditor: () => hair2,
        }),
    };
    global.Il2Cpp.string = s => ({handle: s});
    const api2 = createParameterApi({
        model: () => ctx2,
        cls: () => ({alloc: () => colorView}), text: x => x,
        entries: () => [], details: () => ({}), parameterMetadata: () => ({}),
        selector: () => hairSelector,
        categories: () => [cat2],
        invokeManaged: (o, name, args = []) => name === '.ctor' ? undefined : o.method(name).invoke(...args),
    });
    const res = api2.operations.list_parameters({expected_model: 'curve216', domain: 'hair', category: 'HairFront', scope: 't1/g1/s1'});
    const ids = res.parameters.map(p => p.id);
    assert(ids.includes('hair/t1/g1/s1/0/0/template'), 'templated curve should keep template enum');
    assert(ids.includes('hair/t1/g1/s1/0/0/curve'), 'templated curve should expose curve');
    assert(!ids.includes('hair/t1/g1/s1/0/1/template'), 'template-less 2.16 curve must not emit template enum');
    assert(ids.includes('hair/t1/g1/s1/0/1/curve'), 'template-less 2.16 curve must still expose curve');
    const c2 = res.parameters.find(p => p.id === 'hair/t1/g1/s1/0/1/curve');
    assert.deepEqual(c2.value, [[0, .5], [1, .1]]);
    console.log('VRoid 2.16 template-less curve control compatibility passed');
}
// BoneEditor.UpdateLists() installs override materials on BuildModifier; hair_bones
// tools must clear them when they introduced them, while preserving user-opened overrides,
// and list_hair_bone_groups must expose member strands for each bone group.
{
    let overrideCount = 0;
    let clearCalls = 0;
    const modifier = object({
        ClearBoneGroupOverrideColor: () => { clearCalls += 1; overrideCount = 0; },
    }, {
        _boneGroupOverrideMaterials: object({get_Count: () => overrideCount}),
    });
    const engineWithMod = object({get_BuildModifier: () => modifier});
    const strandPath = object({get_TransferableId: () => 't1', get_HairGroupId: () => 'g1', get_HairStrandId: () => 's1'});
    const groupPath = object({get_TransferableId: () => 't1', get_HairGroupId: () => 'g1'});
    const bonePath = object({get_TransferableId: () => 't1', get_BoneGroupId: () => 'b1'});
    const strandNode = object({get_TranslatedDisplayName: () => 'Cover.04'}, {hairStrandPath: strandPath});
    const hairGroupNode = object({get_TranslatedDisplayName: () => 'Cover', get_Children: () => list(strandNode)}, {hairGroupPath: groupPath});
    const boneGroupNode = object({get_TranslatedDisplayName: () => 'Bone Group', get_Children: () => list(hairGroupNode)}, {boneGroupPath: bonePath});
    const boneEditor = object({
        UpdateLists: () => { overrideCount = 4; },
        get_GroupedBoneGroups: () => list(boneGroupNode),
        get_BoneGroupGeneration: () => object({get_Count: () => 14, get_Edge: () => 0.1}),
        GenHairBoneGroup: () => { overrideCount = 4; },
    });
    const design3 = object({get_HairGroups: () => list(), UpdateLists: () => undefined});
    const hair3 = object({
        get_Model: () => object({SetTransferableType: () => undefined}),
        get_DesignEditor: () => design3,
        get_BoneEditor: () => boneEditor,
    });
    const cat3 = object({get_TranslationKey: () => 'Native.HairFront'},
        {_categoryModel: object({}, {transferableGroupType: 'native-group-type-front'})});
    const ctx3 = {
        token: 'bones1', engine: engineWithMod,
        context: object({
            GetActiveLeafTransferables: () => object({get_Values: () => list(
                object({get_GroupId: () => 'owner-f', get_Type: () => 'TransferableType.N00.HairFront'}))}),
            GetActiveTransferableGroupInfo: () => object({get_Type: () => 'native-group-type-front'}),
        }),
        root: object({
            get_Resources: () => object(),
            get_HairEditor: () => hair3,
        }),
        main: object({get_CurrentFile: () => object({get_Engine: () => object()})}),
    };
    const propVm = object({
        get_BoneCount: () => 1, get_SpringRootRate: () => 0.89, get_Stiffness: () => 0.96,
        get_Gravity: () => 0, get_ColliderRadius: () => 0.001,
    });
    const api3 = createParameterApi({
        model: () => ctx3,
        cls: () => ({alloc: () => propVm}), text: x => x,
        entries: () => [], details: () => ({}), parameterMetadata: () => ({}),
        selector: () => hairSelector,
        categories: () => [cat3],
        invokeManaged: (o, name, args = []) => name === '.ctor' ? undefined : o.method(name).invoke(...args),
    });
    const groupsRes = api3.operations.list_hair_bone_groups({expected_model: 'bones1', category: 'HairFront'});
    assert.equal(groupsRes.groups.length, 1);
    assert.equal(groupsRes.groups[0].strand_count, 1);
    assert.deepEqual(groupsRes.groups[0].strands, [{id: 't1/g1/s1', group_id: 't1/g1', group_label: 'Cover', label: 'Cover.04'}]);
    assert.equal(overrideCount, 0, 'list_hair_bone_groups must clear introduced bone overrides');
    assert.equal(clearCalls, 1);
    api3.operations.list_parameters({expected_model: 'bones1', domain: 'hair_bones', category: 'HairFront'});
    assert.equal(overrideCount, 0, 'list_parameters(hair_bones) must clear introduced bone overrides');
    assert.equal(clearCalls, 2);
    api3.operations.generate_hair_bones({expected_model: 'bones1', category: 'HairFront'});
    assert.equal(overrideCount, 0, 'generate_hair_bones must clear introduced bone overrides');
    assert.equal(clearCalls, 3);
    // Pre-existing user bone overrides must be preserved.
    overrideCount = 3;
    api3.operations.list_hair_bone_groups({expected_model: 'bones1', category: 'HairFront'});
    assert.equal(overrideCount, 4, 'pre-existing bone overrides must not be cleared');
    assert.equal(clearCalls, 3);
    console.log('Hair bone editor override cleanup and strand membership passed');
}
