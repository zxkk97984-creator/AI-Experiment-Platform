import { beforeEach, describe, expect, it, vi } from 'vitest'
const client = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../client.js', () => ({ default: client }))
import { labProgressionAPI } from '../labProgression.js'

describe('分关学习 API 契约', () => {
  beforeEach(() => vi.clearAllMocks())

  it('reads progression and paginated stage attempts', () => {
    labProgressionAPI.getProgression(12)
    labProgressionAPI.listAttempts(12, 'stage-1', { page: 2, page_size: 20 })
    expect(client.get).toHaveBeenNthCalledWith(1, '/labs/records/12/progression')
    expect(client.get).toHaveBeenNthCalledWith(2, '/labs/records/12/stages/stage-1/attempts', { params: { page: 2, page_size: 20 } })
  })

  it('retries a stage check with record/progression revisions and an idempotency key', () => {
    labProgressionAPI.retryStageCheck(12, 'stage-1', {
      expected_record_revision: 4,
      expected_progression_revision: 7,
      client_request_id: 'req-1',
    })
    expect(client.post).toHaveBeenCalledWith('/labs/records/12/stages/stage-1/checks', {
      expected_record_revision: 4,
      expected_progression_revision: 7,
      client_request_id: 'req-1',
    })
  })

  it('encodes stage ids and records teacher decisions with reason and revisions', () => {
    labProgressionAPI.decideStage(12, 'stage/1', { action: 'confirm', reason: '课堂确认', expected_progression_revision: 9, client_request_id: 'req-2' })
    expect(client.post).toHaveBeenCalledWith('/labs/records/12/stages/stage%2F1/decisions', {
      action: 'confirm', reason: '课堂确认', expected_progression_revision: 9, client_request_id: 'req-2',
    })
  })

  it('creates and cancels recovery batches', () => {
    labProgressionAPI.createRecovery(12, { expected_record_revision: 4, client_request_id: 'req-3' })
    labProgressionAPI.cancelRecovery(12, 91)
    expect(client.post).toHaveBeenNthCalledWith(1, '/labs/records/12/recoveries', { expected_record_revision: 4, client_request_id: 'req-3' })
    expect(client.post).toHaveBeenNthCalledWith(2, '/labs/records/12/recoveries/91/cancel')
  })

  it('imports a reference notebook as multipart using the shared entry route even when offeringId is supplied', () => {
    const file = new File(['{}'], 'reference.ipynb', { type: 'application/json' })
    labProgressionAPI.importReferenceNotebook('lesson', 3, file, 11)
    const [url, form, options] = client.post.mock.calls[0]
    expect(url).toBe('/labs/entries/lesson/3/assessment/reference-notebook')
    expect(form.get('file')).toBe(file)
    expect(options.headers['Content-Type']).toBe('multipart/form-data')
  })

  it('uses the shared entry route for reference import and stage check generation', () => {
    const file = new File(['{}'], 'reference.ipynb')
    labProgressionAPI.importReferenceNotebook('module', 4, file)
    labProgressionAPI.generateStageChecks('module', 4, { stages: [] }, 11)
    expect(client.post.mock.calls[0][0]).toBe('/labs/entries/module/4/assessment/reference-notebook')
    expect(client.post.mock.calls[1][0]).toBe('/labs/entries/module/4/assessment/generate-stage-checks')
    expect(client.post.mock.calls[1][1]).toEqual({ stages: [] })
  })

  it('lists, uploads, previews and downloads notebook teaching datasets', () => {
    const file = new File(['a,b\n1,2\n'], 'iris.csv')
    labProgressionAPI.listNotebookDatasets({ page: 1 })
    labProgressionAPI.uploadNotebookDataset(file, 'Iris 教学数据')
    labProgressionAPI.getNotebookDataset(8)
    labProgressionAPI.previewNotebookDataset(8, { file_id: 3, row_limit: 20 })
    labProgressionAPI.getNotebookDatasetFile(8, 3)
    expect(client.get).toHaveBeenNthCalledWith(1, '/labs/notebook-datasets', { params: { page: 1 } })
    const [uploadUrl, form, options] = client.post.mock.calls[0]
    expect(uploadUrl).toBe('/labs/notebook-datasets')
    expect(form.get('task_type')).toBe('notebook')
    expect(form.get('name')).toBe('Iris 教学数据')
    expect(options.headers['Content-Type']).toBe('multipart/form-data')
    expect(client.get).toHaveBeenNthCalledWith(2, '/labs/notebook-datasets/8')
    expect(client.post.mock.calls[1]).toEqual(['/labs/notebook-datasets/8/preview', { file_id: 3, row_limit: 20 }])
    expect(client.get).toHaveBeenNthCalledWith(3, '/labs/notebook-datasets/8/files/3', { responseType: 'blob' })
  })
})
