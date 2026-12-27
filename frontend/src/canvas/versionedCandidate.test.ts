import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { test } from 'node:test';

import {
    createRestoreCommand,
    createTitleEditCommand,
    diagnoseCandidate,
    parseCandidatePayload,
    parseCandidateRevisionPage,
    postCandidateCommand,
    readCandidatePreview,
} from './versionedCandidate';

const id = 'doc_' + '1'.repeat(32);
const digest = 'a'.repeat(64);
const document = {
    schema_version: 3 as const,
    document_id: id,
    revision: 2,
    source: { template_id: 'hero-square-layout2', template_version: 1, template_digest: digest },
    nodes: [
        {
            node_id: 'title',
            node_type: 'text',
            role: 'title',
            locked: false,
            lines: [{ text: '新品', x: 100, y: 120 }],
        },
    ],
};
const payload = {
    document,
    candidate_status: 'persisted_unapproved',
    release_ready: false,
};

test('candidate payload requires exact V3 identity and unapproved status', () => {
    assert.deepEqual(parseCandidatePayload(payload, id), document);
    assert.throws(() => parseCandidatePayload({ ...payload, release_ready: true }, id));
    assert.throws(() => parseCandidatePayload(payload, 'doc_' + '2'.repeat(32)));
    assert.throws(() => parseCandidatePayload({ ...payload, document: { ...document, schema_version: 2 } }, id));
});

test('revision page validates identity, monotonic bounds and evidence digests', () => {
    const page = {
        document_id: id,
        head_revision: 2,
        revisions: [{
            revision: 2,
            title: '新品',
            spec_digest: digest,
            asset_manifest_digest: digest,
            binding_sha256: digest,
        }],
        next_cursor: null,
    };
    assert.deepEqual(parseCandidateRevisionPage(page, id), page);
    assert.throws(() => parseCandidateRevisionPage({ ...page, document_id: 'wrong' }, id));
    assert.throws(() => parseCandidateRevisionPage({ ...page, revisions: [{ ...page.revisions[0], binding_sha256: 'x' }] }, id));
    assert.throws(() => parseCandidateRevisionPage({ ...page, revisions: [{ ...page.revisions[0], revision: 3 }] }, id));
});

test('title edit and historical restore commands bind the exact current revision', () => {
    const command = createTitleEditCommand(document, '新品 ABC', 'v3_command_0001');
    assert.deepEqual(command, {
        command_id: 'v3_command_0001',
        expected_revision: 2,
        actor: 'user',
        operations: [{ op: 'set_text', node_id: 'title', text: '新品 ABC' }],
    });
    assert.throws(() => createTitleEditCommand(document, '新品', 'v3_command_0002'));
    assert.throws(() => createTitleEditCommand(document, '  ', 'v3_command_0003'));
    assert.throws(() => createRestoreCommand(document, 2, 'v3_command_0004'));
    assert.throws(() => createRestoreCommand(document, 3, 'v3_command_0005'));
    assert.deepEqual(createRestoreCommand(document, 1, 'v3_command_0006').operations, [
        { op: 'restore_revision', revision: 1 },
    ]);
});

test('command transport refuses changed identity or approval claims', async () => {
    const command = createTitleEditCommand(document, '新品 ABC', 'v3_command_0007');
    const next = { ...document, revision: 3 };
    const fetcher: typeof fetch = async (url, init) => {
        assert.equal(url, `/api/design-candidates/${id}/commands`);
        assert.equal(init?.method, 'POST');
        assert.equal(new Headers(init?.headers).get('content-type'), 'application/json');
        assert.deepEqual(JSON.parse(String(init?.body)), command);
        return Response.json({
            document: next,
            candidate_status: 'persisted_unapproved',
            release_ready: false,
            command_id: command.command_id,
            replayed: false,
            binding_sha256: digest,
            restored_from: null,
        });
    };
    const result = await postCandidateCommand(id, command, new AbortController().signal, fetcher);
    assert.equal(result.document.revision, 3);
    assert.equal(result.replayed, false);
    await assert.rejects(
        postCandidateCommand(id, command, new AbortController().signal, async () =>
            Response.json({
                document: next,
                candidate_status: 'persisted_unapproved',
                release_ready: true,
                command_id: command.command_id,
                replayed: false,
                binding_sha256: digest,
                restored_from: null,
            }),
        ),
    );
});

test('historical PNG read checks revision, no-store receipt and actual bytes', async () => {
    const png = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);
    const pngDigest = createHash('sha256').update(png).digest('hex');
    const fetcher: typeof fetch = async (url) => {
        assert.equal(url, `/api/design-candidates/${id}/revisions/2/preview.png`);
        return new Response(png, {
            headers: {
                'content-type': 'image/png',
                'cache-control': 'no-store',
                'x-design-revision': '2',
                'x-preview-binding-sha256': digest,
                'x-preview-png-sha256': pngDigest,
                'x-template-preview-only': 'true',
                'x-design-release-ready': 'false',
            },
        });
    };
    const result = await readCandidatePreview(id, 2, new AbortController().signal, fetcher);
    assert.equal(result.digest, pngDigest);
    assert.deepEqual(new Uint8Array(await result.blob.arrayBuffer()), png);
    await assert.rejects(
        readCandidatePreview(id, 1, new AbortController().signal, async () =>
            new Response(png, { headers: { 'content-type': 'image/png' } }),
        ),
    );
});

test('OCR diagnostics preserve exact server JSON for export and reject wrong scope or unknown fields', async () => {
    const preview = {blob: new Blob(), bindingSha256: digest, digest};
    const value = {
        schema_version:'native-candidate-ocr-diagnostic.v3',document_id:id,revision:2,
        binding_sha256:digest,png_sha256:digest,model_profile_sha256:digest,
        observations:[{text:'新品',score:1.0,bbox:[1,2,3,4]}],
        unrecognized_zero_confidence_boxes:[],
        field_checks:['title','price','cta'].map(field=>({field,expected:'新品',status:'REVIEW_REQUIRED',matched_line_indices:[]})),
        runtime:{attested:false},candidate_status:'persisted_unapproved',quality_verified:false,
        release_ready:false,journaled:false,diagnostic_sha256:digest
    };
    const raw=JSON.stringify(value).replace('"score":1','"score":1.0');
    const res=await diagnoseCandidate(id,2,preview,'token',new AbortController().signal,async()=>new Response(raw));
    assert.equal(res.rawJson,raw);
    assert.deepEqual(res.observations,value.observations);
    assert.equal(res.unrecognized_count,0);
    const matches=value.field_checks.map((check,index)=>index===0?{...check,status:'REGION_MATCH',matched_line_indices:[0]}:check);
    const valid={...value,field_checks:matches,unrecognized_zero_confidence_boxes:[[5,6,7,8]]};
    const multiline={...valid,observations:[...value.observations,{text:"特惠",score:.9,bbox:[1,8,3,12]}],field_checks:matches.map((check,index)=>index===0?{...check,matched_line_indices:[0,1]}:check)};
    assert.deepEqual((await diagnoseCandidate(id,2,preview,"token",new AbortController().signal,async()=>Response.json(multiline))).field_checks[0].matched_line_indices,[0,1]);
    const matched=await diagnoseCandidate(id,2,preview,'token',new AbortController().signal,async()=>Response.json(valid));
    assert.deepEqual(matched.field_checks[0].matched_line_indices,[0]);
    assert.equal(matched.unrecognized_count,1);
    const omitted = {...value, field_checks:value.field_checks.map((check,index)=>index===2?{...check,expected:'',status:'OPTIONAL_NOT_PRESENT'}:check)};
    assert.equal((await diagnoseCandidate(id,2,preview,'token',new AbortController().signal,async()=>Response.json(omitted))).field_checks[2].status,'OPTIONAL_NOT_PRESENT');
    for (const check of [
        {...omitted,field_checks:omitted.field_checks.map((item,index)=>index===0?{...item,expected:'',status:'OPTIONAL_NOT_PRESENT'}:item)},
        {...omitted,field_checks:omitted.field_checks.map((item,index)=>index===2?{...item,expected:'x'}:item)},
        {...omitted,field_checks:omitted.field_checks.map((item,index)=>index===2?{...item,matched_line_indices:[0]}:item)},
        {...omitted,schema_version:'native-candidate-ocr-diagnostic.v2'},
    ]) await assert.rejects(diagnoseCandidate(id,2,preview,'token',new AbortController().signal,async()=>Response.json(check)));
    for(const bad of [{...value,revision:1},{...value,release_ready:true},{...value,unexpected:'extra'},
        {...value,observations:[{text:'新品',score:2,bbox:[1,2,3,4]}]},
        {...value,observations:[{text:'新品',score:0.9,bbox:[4,2,3,4]}]},
        {...value,observations:[{text:'',score:0,bbox:[1,2,3,4]}]},
        {...value,unrecognized_zero_confidence_boxes:[[1,2,0,4]]},
        {...valid,field_checks:matches.map((check,index)=>index===0?{...check,matched_line_indices:[8]}:check)},
        {...valid,field_checks:matches.map((check,index)=>index===0?{...check,matched_line_indices:[]}:check)},
        {...valid,field_checks:matches.map((check,index)=>index===1?{...check,status:'REGION_MATCH',matched_line_indices:[0]}:check)},
        {...multiline,field_checks:multiline.field_checks.map((check,index)=>index===0?{...check,matched_line_indices:[0,0]}:check)},
        {...multiline,field_checks:multiline.field_checks.map((check,index)=>index===1?{...check,status:"REGION_MATCH",matched_line_indices:[0,1]}:check)},
        {...valid,observations:[{text:'新品',score:0.3,bbox:[1,2,3,4]}]},
        {...valid,observations:[{text:'新品',score:0.9,bbox:null}]},
        {...value,field_checks:value.field_checks.map((check,index)=>index===0?{...check,matched_line_indices:[0]}:check)}])
        await assert.rejects(diagnoseCandidate(id,2,preview,'token',new AbortController().signal,async()=>Response.json(bad)));
});
