"""Temporary validation-only driver: mutate disposable overlays, read only OCR."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from uuid import uuid4
import httpx

sys.path.insert(0, os.getcwd())
from app.designs.ocr_model_policy import model_directory_sha256
from scripts.verify_ocr_evidence_bundle import _canonical

out,state,det,rec=map(Path,sys.argv[1:])
bundle=out/'smoke/evidence.json'
data=json.loads(bundle.read_text()); journal=data['journal']
digest=(out/'bundle.sha256').read_text().strip()
base='http://127.0.0.1:8765'
endpoint=f"/api/designs/{journal['document_id']}/revisions/{journal['revision']}/ocr-runs/{journal['operation_id']}"
headers={'Authorization':'Bearer '+os.environ['POSTER_SMOKE_EXPORTER_TOKEN']}
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def snapshot():
    with sqlite3.connect(f'file:{state / "designs.sqlite3"}?mode=ro',uri=True) as c:
        cols=[x[1] for x in c.execute('PRAGMA table_info(design_ocr_runs)')]
        rows=c.execute('SELECT * FROM design_ocr_runs ORDER BY operation_id').fetchall()
    assert len(rows)==1 and rows[0][cols.index('status')]=='EXECUTED'
    return hashlib.sha256(_canonical([dict(zip(cols,x)) for x in rows]).encode('utf-8')).hexdigest()
def call(client,path,expected):
    r=client.get(path,headers=headers)
    assert r.status_code==expected,(path,r.status_code)
    return r
def baseline(client):
    assert _canonical(call(client,endpoint,200).json())==_canonical(journal)
    assert _canonical(call(client,endpoint+'/evidence-bundle',200).json())==_canonical(data)
    call(client,endpoint+'/comparison-preview',200)
def run_drift(kind):
    subprocess.run([sys.executable,'-m','scripts.probe_ocr_source_drift','--confirm-isolated-server','--origin',base,'--bundle',str(bundle),'--expected-sha256',digest,'--drift',kind,'--output',str(out/f'{kind}-drift.json')],check=True)
def overlay(target,source):
    subprocess.run(['mount','--bind',str(source),str(target)],check=True)
    subprocess.run(['mount','-o','remount,bind,ro',str(target)],check=True)
def unmount(target): subprocess.run(['umount',str(target)],check=True)
with httpx.Client(base_url=base,timeout=180,trust_env=False,follow_redirects=False,transport=httpx.HTTPTransport(retries=0)) as client:
    before=snapshot(); baseline(client)
    config=det/'config.json'; det_before=model_directory_sha256(det); rec_before=model_directory_sha256(rec)
    config_before=sha(config)
    assets=list((state/'assets').glob('*.bin'))
    assert len(assets)==1
    asset=assets[0]; asset_before=sha(asset); assert asset.stem==asset_before
    model_overlay=state/'model-drift-config.json'; model_overlay.write_bytes(config.read_bytes()+b'\n ')
    asset_overlay=state/'asset-drift.bin'; asset_overlay.write_bytes(asset.read_bytes()+b'\nposter synthetic drift')
    overlay(config,model_overlay)
    try:
        config_during=sha(config); det_during=model_directory_sha256(det)
        assert config_during!=config_before and det_during!=det_before and model_directory_sha256(rec)==rec_before
        assert sha(asset)==asset_before
        run_drift('model'); assert snapshot()==before
    finally: unmount(config)
    assert sha(config)==config_before and model_directory_sha256(det)==det_before
    baseline(client)
    overlay(asset,asset_overlay)
    try:
        asset_during=sha(asset); assert asset_during!=asset_before
        assert model_directory_sha256(det)==det_before and model_directory_sha256(rec)==rec_before
        run_drift('asset'); assert snapshot()==before
    finally: unmount(asset)
    assert sha(asset)==asset_before
    baseline(client)
    r=client.post(f"/api/designs/{journal['document_id']}/commands",json={'command_id':'smoke-stale-'+uuid4().hex,'expected_revision':journal['revision'],'actor':'user','operations':[{'op':'set_text','node_id':'title','text':'已变更的合成标题'}]})
    assert r.status_code==200
    stale={}
    for suffix in ('/comparison-preview','/evidence-bundle'):
        r=call(client,endpoint+suffix,409)
        assert r.json()['error']['code']=='REVISION_CONFLICT'
        stale[suffix]={'http_status':409,'error_code':'REVISION_CONFLICT'}
    assert _canonical(call(client,endpoint,200).json())==_canonical(journal)
    assert snapshot()==before
    report={'status':'LOCAL_SOURCE_DRIFT_AND_STALE_REJECTED_UNATTESTED','model_config_sha256_before':config_before,'model_config_sha256_during':config_during,'model_tree_sha256_before':det_before,'model_tree_sha256_during':det_during,'model_restored':True,'recognition_tree_sha256_unchanged':rec_before,'asset_sha256_before':asset_before,'asset_sha256_during':asset_during,'asset_restored':True,'baseline_export_restored_after_each_drift':True,'stale_revision_rejections':stale,'sqlite_journal_rows':1,'sqlite_journal_sha256_before_after':before,'journal_unchanged':True,'additional_ocr_post_submitted':False,'runtime_attested':False,'quality_verified':False,'release_ready':False}
    (out/'drift-and-stale-summary.json').write_text(json.dumps(report,indent=2)+'\n')
print('Model drift 503; asset drift 409; stale revision 409; original journal unchanged; no extra OCR POST')
