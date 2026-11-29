import { prepareInspection, submitInspection } from './inspectionExecution';
import type { PreparedInspection } from './inspectionExecution';
import type { RepairTransport } from './repairRequests';

type Scope = { document_id: string; revision: number };

export async function executeJointInspection(
    scope: Scope,
    ids: { ocr: string; visual: string },
    token: string,
    read: RepairTransport,
    execute: RepairTransport,
    onSubmit: (prepared: PreparedInspection) => void,
    onReceipt: (prepared: PreparedInspection, status: string) => void,
    signal?: AbortSignal,
) {
    if (!/^ocr_[a-f0-9]{32}$/.test(ids.ocr) || !/^vlm_[a-f0-9]{32}$/.test(ids.visual))
        throw new Error('联合检测操作 ID 无效。');
    const ocr = await prepareInspection(scope, 'ocr', ids.ocr, token, read, signal);
    const visual: PreparedInspection = { ...ocr, kind: 'visual', operation_id: ids.visual };
    signal?.throwIfAborted();
    onSubmit(ocr);
    const first = await submitInspection(ocr, token, execute, signal);
    signal?.throwIfAborted();
    onReceipt(ocr, first.status);
    if (first.status !== 'EXECUTED')
        return { ocr: first.status, visual: 'NOT_SUBMITTED' };
    signal?.throwIfAborted();
    onSubmit(visual);
    const second = await submitInspection(visual, token, execute, signal);
    signal?.throwIfAborted();
    onReceipt(visual, second.status);
    return { ocr: first.status, visual: second.status };
}
