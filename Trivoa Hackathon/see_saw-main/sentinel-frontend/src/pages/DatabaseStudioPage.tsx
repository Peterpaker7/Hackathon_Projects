import axios from 'axios'
import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Database,
  KeyRound,
  LoaderCircle,
  Pencil,
  Plus,
  RefreshCw,
  Save,
  Search,
  Settings2,
  Table2,
  Trash2,
  X,
} from 'lucide-react'
import {
  deleteDatabaseRow,
  fetchDatabaseRows,
  fetchDatabaseTables,
  insertDatabaseRow,
  saveTargetSupabaseConfig,
  updateDatabaseRow,
} from '../services/api'
import type { DbColumn, DbSource, DbTableSchema, SupabaseProjectRef } from '../types/metrics'

function extractError(cause: unknown, fallback: string): string {
  if (axios.isAxiosError(cause)) {
    const data = cause.response?.data as { detail?: unknown; error?: unknown } | undefined
    if (typeof data?.detail === 'string' && data.detail) return data.detail
    if (typeof data?.error === 'string' && data.error) return data.error
    if (cause.message) return cause.message
  }
  if (cause instanceof Error && cause.message) return cause.message
  return fallback
}

function formatCellValue(value: unknown): string {
  if (value === null || value === undefined) return 'NULL'
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function inputStringForValue(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function coerceColumnValue(raw: string, column: DbColumn): unknown {
  const trimmed = raw.trim()
  if (trimmed === '') {
    return column.nullable ? null : ''
  }
  const typ = `${column.type} ${column.format ?? ''}`.toLowerCase()
  if (typ.includes('bool')) {
    if (trimmed === 'true' || trimmed === '1') return true
    if (trimmed === 'false' || trimmed === '0') return false
  }
  if (typ.includes('int') || typ.includes('numeric') || typ.includes('float') || typ.includes('real') || typ.includes('double') || typ.includes('number')) {
    const num = Number(trimmed)
    if (!Number.isNaN(num)) return num
  }
  if (typ.includes('json') || typ.includes('array') || trimmed.startsWith('{') || trimmed.startsWith('[')) {
    try {
      return JSON.parse(trimmed)
    } catch {
      return raw
    }
  }
  return raw
}

export function DatabaseStudioPage() {
  const [source, setSource] = useState<DbSource>('target')
  const [backendLabel, setBackendLabel] = useState('')
  const [configured, setConfigured] = useState(true)
  const [targetUrlDisplay, setTargetUrlDisplay] = useState('')
  const [projects, setProjects] = useState<SupabaseProjectRef[]>([])
  const [projectRef, setProjectRef] = useState('')
  const [projectName, setProjectName] = useState('')

  const [tables, setTables] = useState<DbTableSchema[]>([])
  const [tablesLoading, setTablesLoading] = useState(true)
  const [tableFilter, setTableFilter] = useState('')
  const [selectedTable, setSelectedTable] = useState('')

  const [columns, setColumns] = useState<DbColumn[]>([])
  const [primaryKey, setPrimaryKey] = useState<string | null>(null)
  const [rows, setRows] = useState<Record<string, unknown>[]>([])
  const [totalRows, setTotalRows] = useState<number | null>(null)
  const [offset, setOffset] = useState(0)
  const limit = 50
  const [rowsLoading, setRowsLoading] = useState(false)

  const [showInsert, setShowInsert] = useState(false)
  const [insertDraft, setInsertDraft] = useState<Record<string, string>>({})
  const [inserting, setInserting] = useState(false)

  const [editingRowIndex, setEditingRowIndex] = useState<number | null>(null)
  const [editDraft, setEditDraft] = useState<Record<string, string>>({})
  const [savingRow, setSavingRow] = useState(false)
  const [confirmDeleteIdx, setConfirmDeleteIdx] = useState<number | null>(null)

  const [showTargetConfig, setShowTargetConfig] = useState(false)
  const [targetUrlInput, setTargetUrlInput] = useState('')
  const [targetKeyInput, setTargetKeyInput] = useState('')
  const [savingConfig, setSavingConfig] = useState(false)

  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const filteredTables = useMemo(() => {
    const q = tableFilter.trim().toLowerCase()
    if (!q) return tables
    return tables.filter((t) => t.name.toLowerCase().includes(q))
  }, [tableFilter, tables])

  const activeTableSchema = useMemo(
    () => tables.find((t) => t.name === selectedTable) ?? null,
    [selectedTable, tables],
  )
  const effectivePrimaryKey = primaryKey ?? activeTableSchema?.primary_key ?? null

  const loadRows = useCallback(async (
    tableName: string,
    nextOffset = 0,
    dbSource: DbSource = source,
    ref: string = projectRef,
  ) => {
    if (!tableName) return
    setRowsLoading(true)
    setError(null)
    setEditingRowIndex(null)
    setConfirmDeleteIdx(null)
    try {
      const res = await fetchDatabaseRows(tableName, limit, nextOffset, dbSource, dbSource === 'target' ? ref : '')
      if (!res.ok) {
        setRows([])
        if (res.error) setError(res.error)
        return
      }
      setColumns(res.columns ?? [])
      setPrimaryKey(res.primary_key ?? null)
      setRows(res.rows ?? [])
      setTotalRows(typeof res.total === 'number' ? res.total : null)
      setOffset(nextOffset)
    } catch (cause) {
      setError(extractError(cause, `Unable to fetch rows from "${tableName}".`))
    } finally {
      setRowsLoading(false)
    }
  }, [projectRef, source])

  const loadTables = useCallback(async (dbSource: DbSource, preferTable?: string, ref = '') => {
    setTablesLoading(true)
    setError(null)
    try {
      const res = await fetchDatabaseTables(dbSource, dbSource === 'target' ? ref : '')
      setBackendLabel(res.backend || dbSource)
      setConfigured(res.configured !== false)
      setTargetUrlDisplay(res.target_url || '')
      setProjects(res.projects ?? [])
      setProjectRef(res.project_ref || ref || '')
      setProjectName(res.project_name || '')
      if (res.target_url) setTargetUrlInput((prev) => prev || res.target_url || '')
      if (!res.ok) {
        setTables([])
        setSelectedTable('')
        setRows([])
        if (res.error) setError(res.error)
        return
      }
      const list = res.tables ?? []
      setTables(list)
      const chosen = list.find((t) => t.name === preferTable)?.name ?? list[0]?.name ?? ''
      setSelectedTable(chosen)
      if (chosen) {
        await loadRows(chosen, 0, dbSource, res.project_ref || ref || '')
      } else {
        setColumns([])
        setRows([])
      }
    } catch (cause) {
      setError(extractError(cause, 'Unable to load database tables.'))
    } finally {
      setTablesLoading(false)
    }
  }, [loadRows])

  useEffect(() => {
    let cancelled = false
    const bootstrap = async () => {
      try {
        let activeSource: DbSource = 'target'
        let res = await fetchDatabaseTables('target')
        if (cancelled) return
        if (!res.ok || (res.tables?.length ?? 0) === 0) {
          const primaryRes = await fetchDatabaseTables('primary')
          if (cancelled) return
          if (primaryRes.ok && (primaryRes.tables?.length ?? 0) > 0) {
            activeSource = 'primary'
            res = primaryRes
          }
        }
        setSource(activeSource)
        setBackendLabel(res.backend || activeSource)
        setConfigured(res.configured !== false)
        setTargetUrlDisplay(res.target_url || '')
        setProjects(res.projects ?? [])
        setProjectRef(res.project_ref || '')
        setProjectName(res.project_name || '')
        if (!res.ok) {
          if (res.error) setError(res.error)
          setTablesLoading(false)
          return
        }
        const list = res.tables ?? []
        setTables(list)
        const first = list[0]?.name ?? ''
        setSelectedTable(first)
        if (first) {
          const rowsRes = await fetchDatabaseRows(
            first,
            limit,
            0,
            activeSource,
            activeSource === 'target' ? (res.project_ref || '') : '',
          )
          if (cancelled) return
          if (rowsRes.ok) {
            setColumns(rowsRes.columns ?? [])
            setPrimaryKey(rowsRes.primary_key ?? null)
            setRows(rowsRes.rows ?? [])
            setTotalRows(typeof rowsRes.total === 'number' ? rowsRes.total : null)
          } else if (rowsRes.error) {
            setError(rowsRes.error)
          }
        }
      } catch (cause) {
        if (!cancelled) setError(extractError(cause, 'Unable to inspect database schema.'))
      } finally {
        if (!cancelled) setTablesLoading(false)
      }
    }
    void bootstrap()
    return () => {
      cancelled = true
    }
  }, [])

  const handleSourceSwitch = (nextSource: DbSource) => {
    if (nextSource === source) return
    setSource(nextSource)
    setSelectedTable('')
    setRows([])
    setShowInsert(false)
    setNotice(null)
    void loadTables(nextSource, undefined, nextSource === 'target' ? projectRef : '')
  }

  const handleProjectChange = (nextRef: string) => {
    setProjectRef(nextRef)
    setSelectedTable('')
    setRows([])
    setNotice(null)
    void loadTables('target', undefined, nextRef)
  }

  const handleSelectTable = (tableName: string) => {
    const schema = tables.find((t) => t.name === tableName)
    setSelectedTable(tableName)
    setPrimaryKey(schema?.primary_key ?? null)
    setShowInsert(false)
    setNotice(null)
    setInsertDraft({})
    void loadRows(tableName, 0, source, projectRef)
  }

  const startEditRow = (rowIdx: number, row: Record<string, unknown>) => {
    const draft: Record<string, string> = {}
    for (const col of columns) {
      draft[col.name] = inputStringForValue(row[col.name])
    }
    setEditingRowIndex(rowIdx)
    setEditDraft(draft)
    setConfirmDeleteIdx(null)
  }

  const handleSaveEdit = async (row: Record<string, unknown>) => {
    if (!selectedTable || !primaryKey) return
    const pkVal = row[primaryKey]
    if (pkVal === undefined || pkVal === null) {
      setError(`Row has missing primary key "${primaryKey}".`)
      return
    }
    const changes: Record<string, unknown> = {}
    for (const col of columns) {
      if (col.name === primaryKey) continue
      const nextVal = coerceColumnValue(editDraft[col.name] ?? '', col)
      const prevStr = inputStringForValue(row[col.name])
      if ((editDraft[col.name] ?? '') !== prevStr) {
        changes[col.name] = nextVal
      }
    }
    if (Object.keys(changes).length === 0) {
      setEditingRowIndex(null)
      return
    }
    setSavingRow(true)
    setError(null)
    setNotice(null)
    try {
      await updateDatabaseRow(selectedTable, primaryKey, pkVal, changes, source, source === 'target' ? projectRef : '')
      setEditingRowIndex(null)
      setNotice(`Updated row ${primaryKey}=${String(pkVal)} in "${selectedTable}".`)
      await loadRows(selectedTable, offset, source, projectRef)
    } catch (cause) {
      setError(extractError(cause, 'Failed to save row update.'))
    } finally {
      setSavingRow(false)
    }
  }

  const handleDeleteRow = async (row: Record<string, unknown>) => {
    if (!selectedTable || !primaryKey) return
    const pkVal = row[primaryKey]
    if (pkVal === undefined || pkVal === null) return
    setSavingRow(true)
    setError(null)
    setNotice(null)
    try {
      await deleteDatabaseRow(selectedTable, primaryKey, pkVal as string | number, source, source === 'target' ? projectRef : '')
      setConfirmDeleteIdx(null)
      setNotice(`Deleted row ${primaryKey}=${String(pkVal)} from "${selectedTable}".`)
      await loadRows(selectedTable, offset, source, projectRef)
    } catch (cause) {
      setError(extractError(cause, 'Failed to delete row.'))
    } finally {
      setSavingRow(false)
    }
  }

  const handleInsertSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (!selectedTable) return
    const payloadRow: Record<string, unknown> = {}
    for (const col of columns) {
      const raw = insertDraft[col.name] ?? ''
      if (raw.trim() === '' && (col.primary_key || col.nullable || col.default !== undefined)) {
        continue
      }
      payloadRow[col.name] = coerceColumnValue(raw, col)
    }
    if (Object.keys(payloadRow).length === 0) {
      setError('Enter at least one field value to insert a row.')
      return
    }
    setInserting(true)
    setError(null)
    setNotice(null)
    try {
      await insertDatabaseRow(selectedTable, payloadRow, source, source === 'target' ? projectRef : '')
      setInsertDraft({})
      setShowInsert(false)
      setNotice(`Inserted new row into "${selectedTable}".`)
      await loadTables(source, selectedTable, source === 'target' ? projectRef : '')
    } catch (cause) {
      setError(extractError(cause, 'Failed to insert row.'))
    } finally {
      setInserting(false)
    }
  }

  const handleSaveTargetConfig = async (event: FormEvent) => {
    event.preventDefault()
    setSavingConfig(true)
    setError(null)
    setNotice(null)
    try {
      await saveTargetSupabaseConfig({
        url: targetUrlInput.trim(),
        service_key: targetKeyInput.trim() || undefined,
      })
      setTargetKeyInput('')
      setShowTargetConfig(false)
      setNotice('Saved Target App Supabase credentials.')
      if (source === 'target') {
        await loadTables('target')
      }
    } catch (cause) {
      setError(extractError(cause, 'Unable to save Target Supabase configuration.'))
    } finally {
      setSavingConfig(false)
    }
  }

  const displayColumns = useMemo<DbColumn[]>(() => {
    if (columns.length > 0) return columns
    const sample = rows[0]
    if (!sample) return []
    return Object.keys(sample).map((name): DbColumn => ({ name, type: 'text', nullable: true }))
  }, [columns, rows])

  return (
    <div className="page-content">
      <div className="page-title-row">
        <div>
          <span className="eyebrow">Database Studio</span>
          <h2>Supabase &amp; Application Table Editor</h2>
          <p>Inspect schemas, browse live rows, insert records, inline-edit values, or remove rows across SeeSaw DB and your target app Supabase database.</p>
        </div>
        <div className="studio-header-actions">
          <div className="segmented-toggle">
            <button
              type="button"
              className={source === 'primary' ? 'active' : ''}
              onClick={() => handleSourceSwitch('primary')}
            >
              <Database size={13} /> SeeSaw DB
            </button>
            <button
              type="button"
              className={source === 'target' ? 'active' : ''}
              onClick={() => handleSourceSwitch('target')}
            >
              <Database size={13} /> Target App DB
            </button>
          </div>
          <button
            className="action-button secondary"
            type="button"
            onClick={() => setShowTargetConfig((s) => !s)}
          >
            <Settings2 size={14} /> Target DB Keys
          </button>
          <button
            className="action-button secondary"
            type="button"
            onClick={() => void loadTables(source, selectedTable)}
            disabled={tablesLoading}
          >
            <RefreshCw size={14} className={tablesLoading ? 'spinning' : ''} /> Reload
          </button>
        </div>
      </div>

      {showTargetConfig && (
        <section className="panel">
          <div className="panel-header">
            <div>
              <span className="eyebrow">Target Application Supabase</span>
              <h3>Connect Target App Database</h3>
            </div>
            <KeyRound size={16} />
          </div>
          <form className="settings-form" onSubmit={(e) => void handleSaveTargetConfig(e)}>
            <div className="target-form-grid">
              <div className="field-group">
                <label htmlFor="target-sb-url">Target Supabase Project URL</label>
                <input
                  id="target-sb-url"
                  type="url"
                  placeholder="https://xxxx.supabase.co"
                  value={targetUrlInput}
                  onChange={(e) => setTargetUrlInput(e.target.value)}
                  required
                />
              </div>
              <div className="field-group">
                <label htmlFor="target-sb-key">Service Role Key (or Anon Key)</label>
                <input
                  id="target-sb-key"
                  type="password"
                  placeholder="Leave blank to keep existing key"
                  value={targetKeyInput}
                  onChange={(e) => setTargetKeyInput(e.target.value)}
                />
              </div>
            </div>
            <div className="form-actions">
              <button className="action-button" type="submit" disabled={savingConfig}>
                {savingConfig ? <LoaderCircle size={14} className="spinning" /> : <Save size={14} />}
                Save Target Supabase Keys
              </button>
              <button className="action-button secondary" type="button" onClick={() => setShowTargetConfig(false)}>
                Close
              </button>
            </div>
          </form>
        </section>
      )}

      {error && (
        <div className="data-error" role="alert">
          {error}
        </div>
      )}

      {notice && (
        <div className="success-banner">
          <Check size={15} />
          <span>{notice}</span>
        </div>
      )}

      <div className="db-workbench">
        <aside className="panel studio-explorer">
          <div className="panel-header">
            <div>
              <span className="eyebrow">{backendLabel ? backendLabel.toUpperCase() : 'SCHEMA'}</span>
              <h3>{tables.length} tables</h3>
            </div>
            <Table2 size={16} />
          </div>
          {targetUrlDisplay && source === 'target' && (
            <div className="db-target-badge" title={targetUrlDisplay}>
              {projectName ? `${projectName} · ` : ''}{targetUrlDisplay}
            </div>
          )}
          {source === 'target' && projects.length > 0 && (
            <div className="branch-select-wrap" style={{ width: '100%' }}>
              <Database size={13} />
              <select
                aria-label="Select Supabase project"
                value={projectRef}
                onChange={(e) => handleProjectChange(e.target.value)}
                style={{ width: '100%' }}
              >
                {projects.map((proj) => (
                  <option key={proj.id} value={proj.id}>
                    {proj.name} ({proj.id})
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="studio-search-box">
            <Search size={14} />
            <input
              type="search"
              placeholder="Filter tables..."
              value={tableFilter}
              onChange={(e) => setTableFilter(e.target.value)}
            />
          </div>
          <div className="studio-file-list">
            {tablesLoading ? (
              <div className="studio-empty">
                <LoaderCircle size={16} className="spinning" /> Discovering tables…
              </div>
            ) : !configured && source === 'target' ? (
              <div className="studio-empty-cta">
                <p>Configure your target app Supabase URL and Service Role key to browse and edit its tables.</p>
                <button className="action-button compact" type="button" onClick={() => setShowTargetConfig(true)}>
                  Configure Target DB
                </button>
              </div>
            ) : filteredTables.length === 0 ? (
              <div className="studio-empty">No tables found.</div>
            ) : (
              filteredTables.map((tbl) => (
                <button
                  key={tbl.name}
                  type="button"
                  className={`studio-file-item${tbl.name === selectedTable ? ' active' : ''}`}
                  onClick={() => handleSelectTable(tbl.name)}
                >
                  <span className="studio-file-name">
                    <Table2 size={13} />
                    <span>{tbl.name}</span>
                  </span>
                  <small>
                    {typeof tbl.row_count === 'number' ? `${tbl.row_count} rows` : `${tbl.columns.length} cols`}
                  </small>
                </button>
              ))
            )}
          </div>
        </aside>

        <section className="panel db-main-pane">
          {!selectedTable ? (
            <div className="studio-placeholder">
              <Database size={28} />
              <h3>Select a table to inspect or edit rows</h3>
              <p>Choose any table from the schema list on the left to view records, insert rows, or update cell values.</p>
            </div>
          ) : (
            <>
              <div className="db-table-toolbar">
                <div className="db-table-meta">
                  <h3>{selectedTable}</h3>
                  {effectivePrimaryKey ? (
                    <span className="status-pill tone-healthy">PK: {effectivePrimaryKey}</span>
                  ) : (
                    <span className="status-pill tone-warning">Read-only (no primary key)</span>
                  )}
                  <span className="state-badge">
                    {totalRows !== null ? `${totalRows} total rows` : `${rows.length} rows loaded`}
                  </span>
                </div>
                <div className="studio-toolbar-buttons">
                  <button
                    className="action-button compact"
                    type="button"
                    onClick={() => setShowInsert((s) => !s)}
                  >
                    <Plus size={13} /> {showInsert ? 'Hide Insert Form' : 'Insert Row'}
                  </button>
                  <button
                    className="action-button secondary compact"
                    type="button"
                    onClick={() => void loadRows(selectedTable, offset, source)}
                    disabled={rowsLoading}
                  >
                    <RefreshCw size={13} className={rowsLoading ? 'spinning' : ''} /> Refresh Rows
                  </button>
                </div>
              </div>

              {activeTableSchema && activeTableSchema.columns.length > 0 && (
                <div className="db-schema-strip">
                  {activeTableSchema.columns.map((col) => (
                    <span key={col.name} className="schema-col-chip">
                      <strong>{col.name}</strong>
                      <small>{col.format || col.type}</small>
                      {col.primary_key && <em>PK</em>}
                    </span>
                  ))}
                </div>
              )}

              {showInsert && (
                <form className="db-insert-panel" onSubmit={(e) => void handleInsertSubmit(e)}>
                  <div className="db-insert-grid">
                    {displayColumns.map((col) => (
                      <div className="field-group" key={col.name}>
                        <label htmlFor={`ins-${col.name}`}>
                          {col.name} <small>({col.format || col.type}{col.primary_key ? ', PK' : ''})</small>
                        </label>
                        <input
                          id={`ins-${col.name}`}
                          type="text"
                          placeholder={col.primary_key || col.nullable ? 'Optional (auto / NULL)' : 'Value'}
                          value={insertDraft[col.name] ?? ''}
                          onChange={(e) => setInsertDraft((prev) => ({ ...prev, [col.name]: e.target.value }))}
                        />
                      </div>
                    ))}
                  </div>
                  <div className="form-actions">
                    <button className="action-button compact" type="submit" disabled={inserting}>
                      {inserting ? <LoaderCircle size={13} className="spinning" /> : <Save size={13} />}
                      Insert Record
                    </button>
                    <button className="action-button secondary compact" type="button" onClick={() => setShowInsert(false)}>
                      Cancel
                    </button>
                  </div>
                </form>
              )}

              {rowsLoading ? (
                <div className="state-card">
                  <LoaderCircle className="spinning" size={18} /> Loading rows…
                </div>
              ) : rows.length === 0 ? (
                <div className="state-card">
                  <Table2 size={18} /> <span>Table &quot;{selectedTable}&quot; currently has no rows on this page.</span>
                </div>
              ) : (
                <div className="table-scroll">
                  <table className="data-table db-rows-table">
                    <thead>
                      <tr>
                        {displayColumns.map((col) => (
                          <th key={col.name}>
                            {col.name}
                            {col.name === primaryKey && <span className="pk-dot"> PK</span>}
                          </th>
                        ))}
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row, rowIdx) => {
                        const isEditing = editingRowIndex === rowIdx
                        const isConfirmDelete = confirmDeleteIdx === rowIdx
                        const pkKey = primaryKey ? `${String(row[primaryKey])}-${rowIdx}` : String(rowIdx)
                        return (
                          <tr key={pkKey}>
                            {displayColumns.map((col) => {
                              const cellVal = row[col.name]
                              const editableCol = isEditing && col.name !== primaryKey
                              return (
                                <td key={col.name}>
                                  {editableCol ? (
                                    <input
                                      aria-label={`Edit ${col.name}`}
                                      className="db-cell-input"
                                      type="text"
                                      value={editDraft[col.name] ?? ''}
                                      onChange={(e) => setEditDraft((prev) => ({ ...prev, [col.name]: e.target.value }))}
                                    />
                                  ) : (
                                    <span className="db-cell-text" title={formatCellValue(cellVal)}>
                                      {formatCellValue(cellVal)}
                                    </span>
                                  )}
                                </td>
                              )
                            })}
                            <td className="db-row-actions">
                              {isEditing ? (
                                <>
                                  <button
                                    className="action-button compact"
                                    type="button"
                                    onClick={() => void handleSaveEdit(row)}
                                    disabled={savingRow}
                                  >
                                    {savingRow ? <LoaderCircle size={12} className="spinning" /> : <Save size={12} />} Save
                                  </button>
                                  <button
                                    className="action-button secondary compact"
                                    type="button"
                                    onClick={() => setEditingRowIndex(null)}
                                    disabled={savingRow}
                                  >
                                    <X size={12} /> Cancel
                                  </button>
                                </>
                              ) : isConfirmDelete ? (
                                <>
                                  <button
                                    className="action-button danger compact"
                                    type="button"
                                    onClick={() => void handleDeleteRow(row)}
                                    disabled={savingRow}
                                  >
                                    Confirm Delete
                                  </button>
                                  <button
                                    className="action-button secondary compact"
                                    type="button"
                                    onClick={() => setConfirmDeleteIdx(null)}
                                  >
                                    Cancel
                                  </button>
                                </>
                              ) : (
                                <>
                                  <button
                                    className="action-button secondary compact"
                                    type="button"
                                    disabled={!primaryKey}
                                    title={primaryKey ? 'Edit row values' : 'Requires primary key to edit'}
                                    onClick={() => startEditRow(rowIdx, row)}
                                  >
                                    <Pencil size={12} /> Edit
                                  </button>
                                  <button
                                    className="action-button secondary compact"
                                    type="button"
                                    disabled={!primaryKey}
                                    title={primaryKey ? 'Delete row' : 'Requires primary key to delete'}
                                    onClick={() => setConfirmDeleteIdx(rowIdx)}
                                  >
                                    <Trash2 size={12} />
                                  </button>
                                </>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="db-pagination">
                <span>
                  Showing {rows.length === 0 ? 0 : offset + 1}–{offset + rows.length}
                  {totalRows !== null ? ` of ${totalRows}` : ''}
                </span>
                <div className="studio-toolbar-buttons">
                  <button
                    className="action-button secondary compact"
                    type="button"
                    disabled={offset === 0 || rowsLoading}
                    onClick={() => void loadRows(selectedTable, Math.max(0, offset - limit), source, projectRef)}
                  >
                    <ChevronLeft size={13} /> Prev
                  </button>
                  <button
                    className="action-button secondary compact"
                    type="button"
                    disabled={rows.length < limit || (totalRows !== null && offset + limit >= totalRows) || rowsLoading}
                    onClick={() => void loadRows(selectedTable, offset + limit, source, projectRef)}
                  >
                    Next <ChevronRight size={13} />
                  </button>
                </div>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  )
}
