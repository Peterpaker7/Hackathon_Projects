import axios from 'axios'
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { Link } from 'react-router-dom'
import {
  AlertTriangle,
  Bot,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  ExternalLink,
  FileCode2,
  Folder,
  FolderGit2,
  FolderOpen,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Search,
  SendHorizontal,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  Wand2,
} from 'lucide-react'
import {
  analyzeCodeFile,
  assistCodeEdit,
  commitCodeFile,
  fetchCodeBranches,
  fetchCodeFile,
  fetchCodeTree,
} from '../services/api'
import type {
  CodeAnalysisResult,
  CodeAssistResult,
  CodeBranch,
  CodeIssue,
  CodeTreeFile,
} from '../types/metrics'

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

function severityTone(severity: string): string {
  const s = severity.toLowerCase()
  if (s === 'critical' || s === 'high') return 'tone-critical'
  if (s === 'medium') return 'tone-warning'
  if (s === 'low' || s === 'info') return 'tone-info'
  return 'tone-muted'
}

function formatBytes(size?: number | null): string {
  if (typeof size !== 'number' || Number.isNaN(size)) return ''
  if (size < 1024) return `${size} B`
  return `${(size / 1024).toFixed(1)} KB`
}

interface TreeFolderNode {
  name: string
  path: string
  folders: TreeFolderNode[]
  files: Array<{ name: string; file: CodeTreeFile }>
  totalFiles: number
}

interface MutableFolderNode {
  name: string
  path: string
  folderMap: Map<string, MutableFolderNode>
  files: Array<{ name: string; file: CodeTreeFile }>
}

function finalizeFolderNode(node: MutableFolderNode): TreeFolderNode {
  const folders = Array.from(node.folderMap.values())
    .sort((a, b) => a.name.localeCompare(b.name))
    .map(finalizeFolderNode)
  const files = [...node.files].sort((a, b) => a.name.localeCompare(b.name))
  const totalFiles = files.length + folders.reduce((sum, sub) => sum + sub.totalFiles, 0)
  return { name: node.name, path: node.path, folders, files, totalFiles }
}

function buildFileTree(fileList: CodeTreeFile[]): TreeFolderNode {
  const root: MutableFolderNode = { name: '', path: '', folderMap: new Map(), files: [] }
  for (const file of fileList) {
    const parts = file.path.split('/').filter(Boolean)
    if (parts.length === 0) continue
    let current = root
    for (let i = 0; i < parts.length - 1; i += 1) {
      const seg = parts[i]
      const folderPath = current.path ? `${current.path}/${seg}` : seg
      let child = current.folderMap.get(seg)
      if (!child) {
        child = { name: seg, path: folderPath, folderMap: new Map(), files: [] }
        current.folderMap.set(seg, child)
      }
      current = child
    }
    current.files.push({ name: parts[parts.length - 1], file })
  }
  return finalizeFolderNode(root)
}

function collectAllFolderPaths(node: TreeFolderNode, acc: string[] = []): string[] {
  for (const sub of node.folders) {
    acc.push(sub.path)
    collectAllFolderPaths(sub, acc)
  }
  return acc
}

function FileTreeBranch({
  node,
  depth,
  expandedFolders,
  forceExpand,
  activePath,
  isDirty,
  onToggleFolder,
  onOpenFile,
}: {
  node: TreeFolderNode
  depth: number
  expandedFolders: Record<string, boolean>
  forceExpand: boolean
  activePath: string
  isDirty: boolean
  onToggleFolder: (folderPath: string) => void
  onOpenFile: (filePath: string) => void
}) {
  return (
    <>
      {node.folders.map((folder) => {
        const isOpen = forceExpand || Boolean(expandedFolders[folder.path])
        return (
          <div key={folder.path} className="tree-folder-group">
            <button
              type="button"
              className={`studio-folder-item${isOpen ? ' open' : ''}`}
              style={{ paddingLeft: `${depth * 14 + 8}px` }}
              onClick={() => onToggleFolder(folder.path)}
              title={folder.path}
            >
              <span className="studio-file-name">
                {isOpen ? <ChevronDown size={13} className="tree-chevron" /> : <ChevronRight size={13} className="tree-chevron" />}
                {isOpen ? <FolderOpen size={14} className="tree-folder-icon open" /> : <Folder size={14} className="tree-folder-icon" />}
                <span>{folder.name}</span>
              </span>
              <small>{folder.totalFiles}</small>
            </button>
            {isOpen && (
              <FileTreeBranch
                node={folder}
                depth={depth + 1}
                expandedFolders={expandedFolders}
                forceExpand={forceExpand}
                activePath={activePath}
                isDirty={isDirty}
                onToggleFolder={onToggleFolder}
                onOpenFile={onOpenFile}
              />
            )}
          </div>
        )
      })}
      {node.files.map(({ name, file }) => {
        const active = file.path === activePath
        return (
          <button
            key={file.path}
            type="button"
            className={`studio-file-item${active ? ' active' : ''}`}
            style={{ paddingLeft: `${depth * 14 + 24}px` }}
            onClick={() => onOpenFile(file.path)}
            title={file.path}
          >
            <span className="studio-file-name">
              <FileCode2 size={13} />
              <span>{name}</span>
            </span>
            <small>{active && isDirty ? '•' : formatBytes(file.size)}</small>
          </button>
        )
      })}
    </>
  )
}

const QUICK_AGENT_ACTIONS = [
  {
    label: 'Harden Security',
    shortLabel: 'Harden',
    prompt: 'Harden security & replace unsafe patterns',
    icon: ShieldAlert,
  },
  {
    label: 'Error Handling',
    shortLabel: 'Error Guards',
    prompt: 'Improve error handling & edge-case checks',
    icon: AlertTriangle,
  },
  {
    label: 'Refactor Cleanly',
    shortLabel: 'Refactor',
    prompt: 'Refactor into cleaner functions & improve readability',
    icon: Sparkles,
  },
  {
    label: 'Types & Docs',
    shortLabel: 'Types & Docs',
    prompt: 'Add strict types and concise docstrings',
    icon: FileCode2,
  },
] as const

interface AgentChatTurn {
  id: string
  prompt: string
  targetPath: string
  createdAt: string
  beforeContent: string
  result?: CodeAssistResult
  error?: string
  applied?: boolean
}

interface DiffLineItem {
  kind: 'context' | 'add' | 'del'
  text: string
}

function buildCompactLineDiff(beforeText: string, afterText: string): {
  added: number
  removed: number
  hasChanges: boolean
  lines: DiffLineItem[]
} {
  const normA = beforeText.replace(/\r\n/g, '\n').replace(/\n+$/, '')
  const normB = afterText.replace(/\r\n/g, '\n').replace(/\n+$/, '')
  if (normA === normB) {
    return { added: 0, removed: 0, hasChanges: false, lines: [] }
  }
  const a = normA.split('\n')
  const b = normB.split('\n')
  let prefix = 0
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix]) {
    prefix += 1
  }
  let suffix = 0
  while (
    suffix < a.length - prefix &&
    suffix < b.length - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  ) {
    suffix += 1
  }

  const midA = a.slice(prefix, a.length - suffix)
  const midB = b.slice(prefix, b.length - suffix)
  const out: DiffLineItem[] = []
  const ctxBefore = Math.max(0, prefix - 2)
  for (let i = ctxBefore; i < prefix; i += 1) {
    out.push({ kind: 'context', text: a[i] })
  }
  for (const line of midA) out.push({ kind: 'del', text: line })
  for (const line of midB) out.push({ kind: 'add', text: line })
  const ctxAfterEnd = Math.min(a.length, a.length - suffix + 2)
  for (let i = a.length - suffix; i < ctxAfterEnd; i += 1) {
    out.push({ kind: 'context', text: a[i] })
  }
  return { added: midB.length, removed: midA.length, hasChanges: midA.length > 0 || midB.length > 0, lines: out }
}

export function CodeStudioPage() {
  const [configured, setConfigured] = useState(true)
  const [repoName, setRepoName] = useState('')
  const [branches, setBranches] = useState<CodeBranch[]>([])
  const [selectedBranch, setSelectedBranch] = useState('')
  const [files, setFiles] = useState<CodeTreeFile[]>([])
  const [treeTruncated, setTreeTruncated] = useState(false)
  const [treeLoading, setTreeLoading] = useState(true)
  const [fileFilter, setFileFilter] = useState('')
  const [expandedFolders, setExpandedFolders] = useState<Record<string, boolean>>({})

  const [activePath, setActivePath] = useState('')
  const [fileSha, setFileSha] = useState('')
  const [fileUrl, setFileUrl] = useState('')
  const [originalContent, setOriginalContent] = useState('')
  const [editorContent, setEditorContent] = useState('')
  const [fileLoading, setFileLoading] = useState(false)

  const [commitMode, setCommitMode] = useState<'commit' | 'pr'>('commit')
  const [commitMessage, setCommitMessage] = useState('')
  const [prBranch, setPrBranch] = useState('')
  const [committing, setCommitting] = useState(false)

  const [rightTab, setRightTab] = useState<'security' | 'assistant'>('security')
  const [analyzing, setAnalyzing] = useState(false)
  const [analysis, setAnalysis] = useState<CodeAnalysisResult | null>(null)
  const [viewMode, setViewMode] = useState<'edit' | 'annotated'>('edit')

  const [aiInstruction, setAiInstruction] = useState('')
  const [assisting, setAssisting] = useState(false)
  const [agentTurns, setAgentTurns] = useState<AgentChatTurn[]>([])
  const [agentViewMode, setAgentViewMode] = useState<Record<string, 'diff' | 'full'>>({})
  const [copiedTurnId, setCopiedTurnId] = useState<string | null>(null)
  const timelineRef = useRef<HTMLDivElement | null>(null)

  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<{ text: string; url?: string } | null>(null)

  const isDirty = Boolean(activePath) && editorContent !== originalContent

  useEffect(() => {
    const el = timelineRef.current
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  }, [agentTurns, assisting])

  const filteredFiles = useMemo(() => {
    const q = fileFilter.trim().toLowerCase()
    if (!q) return files
    return files.filter((f) => f.path.toLowerCase().includes(q))
  }, [fileFilter, files])

  const fileTree = useMemo(() => buildFileTree(filteredFiles), [filteredFiles])
  const allFolderPaths = useMemo(() => collectAllFolderPaths(fileTree), [fileTree])
  const anyExpanded = useMemo(
    () => allFolderPaths.some((p) => expandedFolders[p]),
    [allFolderPaths, expandedFolders],
  )

  const flaggedLineMap = useMemo(() => {
    const map = new Map<number, CodeIssue[]>()
    for (const issue of analysis?.issues ?? []) {
      const start = Math.max(1, issue.line ?? issue.line_start ?? 1)
      const end = Math.max(start, issue.end_line ?? issue.line_end ?? start)
      for (let ln = start; ln <= end; ln += 1) {
        const list = map.get(ln) ?? []
        list.push(issue)
        map.set(ln, list)
      }
    }
    return map
  }, [analysis])

  const loadTree = useCallback(async (ref?: string) => {
    setTreeLoading(true)
    setError(null)
    try {
      const tree = await fetchCodeTree(ref || undefined)
      if (!tree.ok) {
        setConfigured(tree.configured !== false)
        setFiles([])
        if (tree.error) setError(tree.error)
        return
      }
      setConfigured(true)
      if (tree.repo) setRepoName(tree.repo)
      setFiles(tree.files ?? [])
      setTreeTruncated(Boolean(tree.truncated))
    } catch (cause) {
      setError(extractError(cause, 'Unable to load repository file tree.'))
    } finally {
      setTreeLoading(false)
    }
  }, [])

  const openFile = useCallback(async (path: string, ref?: string) => {
    setFileLoading(true)
    setError(null)
    setNotice(null)
    setAnalysis(null)
    setAgentTurns([])
    setViewMode('edit')
    try {
      const res = await fetchCodeFile(path, ref || undefined)
      if (!res.ok) {
        setError(res.error || `Unable to read ${path}`)
        return
      }
      setActivePath(res.path || path)
      setFileSha(res.sha || '')
      setFileUrl(res.html_url || '')
      setOriginalContent(res.content ?? '')
      setEditorContent(res.content ?? '')
      setCommitMessage(`Update ${res.path || path}`)
      const parts = (res.path || path).split('/').filter(Boolean)
      if (parts.length > 1) {
        setExpandedFolders((prev) => {
          const next = { ...prev }
          let curr = ''
          for (let i = 0; i < parts.length - 1; i += 1) {
            curr = curr ? `${curr}/${parts[i]}` : parts[i]
            next[curr] = true
          }
          return next
        })
      }
    } catch (cause) {
      setError(extractError(cause, `Failed to read ${path}`))
    } finally {
      setFileLoading(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    const bootstrap = async () => {
      try {
        const br = await fetchCodeBranches()
        if (cancelled) return
        if (!br.ok) {
          setConfigured(br.configured !== false)
          if (br.error) setError(br.error)
          setTreeLoading(false)
          return
        }
        setConfigured(true)
        setRepoName(br.repo || '')
        setBranches(br.branches ?? [])
        const branchName = br.default_branch || br.branches?.[0]?.name || 'main'
        setSelectedBranch(branchName)
        const tree = await fetchCodeTree(branchName)
        if (cancelled) return
        if (tree.ok) {
          setFiles(tree.files ?? [])
          setTreeTruncated(Boolean(tree.truncated))
        } else if (tree.error) {
          setError(tree.error)
        }
      } catch (cause) {
        if (!cancelled) setError(extractError(cause, 'Unable to connect to GitHub repository.'))
      } finally {
        if (!cancelled) setTreeLoading(false)
      }
    }
    void bootstrap()
    return () => {
      cancelled = true
    }
  }, [])

  const handleBranchChange = (nextBranch: string) => {
    setSelectedBranch(nextBranch)
    setActivePath('')
    setOriginalContent('')
    setEditorContent('')
    setExpandedFolders({})
    setAnalysis(null)
    setAgentTurns([])
    void loadTree(nextBranch)
  }

  const toggleFolder = (folderPath: string) => {
    setExpandedFolders((prev) => ({ ...prev, [folderPath]: !prev[folderPath] }))
  }

  const toggleAllFolders = () => {
    if (anyExpanded) {
      setExpandedFolders({})
      return
    }
    const next: Record<string, boolean> = {}
    for (const p of allFolderPaths) next[p] = true
    setExpandedFolders(next)
  }

  const handleAnalyze = async () => {
    if (!activePath) return
    setAnalyzing(true)
    setError(null)
    setRightTab('security')
    try {
      const res = await analyzeCodeFile(activePath, editorContent)
      setAnalysis(res)
      if (!res.ok && res.error) setError(res.error)
    } catch (cause) {
      setError(extractError(cause, 'Code analysis failed.'))
    } finally {
      setAnalyzing(false)
    }
  }

  const handleAssist = async (promptText?: string) => {
    const instruction = (promptText ?? aiInstruction).trim()
    if (!activePath || !instruction) return

    const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    const snapshot = editorContent
    const pendingTurn: AgentChatTurn = {
      id: turnId,
      prompt: instruction,
      targetPath: activePath,
      createdAt: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      beforeContent: snapshot,
    }

    setAgentTurns((prev) => [...prev, pendingTurn])
    if (!promptText) setAiInstruction('')
    setAssisting(true)
    setError(null)
    setRightTab('assistant')

    try {
      const res = await assistCodeEdit(activePath, snapshot, instruction)
      setAgentTurns((prev) =>
        prev.map((t) => (t.id === turnId ? { ...t, result: res, error: !res.ok && res.error ? res.error : undefined } : t)),
      )
      if (!res.ok && res.error) setError(res.error)
    } catch (cause) {
      const msg = extractError(cause, 'AI code assistant failed.')
      setAgentTurns((prev) => prev.map((t) => (t.id === turnId ? { ...t, error: msg } : t)))
    } finally {
      setAssisting(false)
    }
  }

  const applyIssueFix = (issue: CodeIssue) => {
    const vulnerable = issue.vulnerable_code ?? issue.vulnerable_snippet ?? ''
    const replacement = issue.replacement_line ?? issue.fixed_code ?? issue.stronger_alternative ?? ''
    if (!replacement) return

    let nextContent = editorContent
    if (vulnerable && editorContent.includes(vulnerable)) {
      nextContent = editorContent.replace(vulnerable, replacement)
    } else {
      const lines = editorContent.split('\n')
      const start = Math.max(1, issue.line ?? issue.line_start ?? 1)
      const end = Math.max(start, issue.end_line ?? issue.line_end ?? start)
      if (start <= lines.length) {
        lines.splice(start - 1, end - start + 1, ...replacement.split('\n'))
        nextContent = lines.join('\n')
      }
    }
    setEditorContent(nextContent)
    setNotice({ text: `Applied stronger alternative for "${issue.title}" to editor. Review and commit when ready.` })
  }

  const applyFullPatch = () => {
    if (!analysis?.patched_content) return
    setEditorContent(analysis.patched_content)
    setNotice({ text: 'Applied full security & quality patch to editor. Review changes before committing.' })
  }

  const applyAgentTurn = (turn: AgentChatTurn) => {
    if (!turn.result?.updated_content) return
    setEditorContent(turn.result.updated_content)
    setAgentTurns((prev) => prev.map((t) => (t.id === turn.id ? { ...t, applied: true } : { ...t, applied: false })))
    setNotice({ text: `Applied AI edit for "${turn.targetPath}" to editor. Review and commit when ready.` })
  }

  const revertAgentTurn = (turn: AgentChatTurn) => {
    setEditorContent(turn.beforeContent)
    setAgentTurns((prev) => prev.map((t) => (t.id === turn.id ? { ...t, applied: false } : t)))
    setNotice({ text: `Reverted AI edit on "${turn.targetPath}".` })
  }

  const copyTurnCode = async (turnId: string, content: string) => {
    try {
      await navigator.clipboard.writeText(content)
      setCopiedTurnId(turnId)
      window.setTimeout(() => setCopiedTurnId((curr) => (curr === turnId ? null : curr)), 1800)
    } catch {
      // Ignore clipboard failure in restricted contexts
    }
  }

  const handlePromptKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault()
      if (activePath && !assisting && aiInstruction.trim()) {
        void handleAssist()
      }
    }
  }

  const handleCommit = async () => {
    if (!activePath) return
    setCommitting(true)
    setError(null)
    setNotice(null)
    try {
      const res = await commitCodeFile({
        path: activePath,
        content: editorContent,
        message: commitMessage.trim() || `Update ${activePath}`,
        branch: commitMode === 'pr' ? prBranch.trim() || undefined : selectedBranch || undefined,
        base_branch: commitMode === 'pr' ? selectedBranch || undefined : undefined,
        sha: commitMode === 'commit' ? fileSha || undefined : undefined,
        mode: commitMode,
        pr_title: commitMode === 'pr' ? commitMessage.trim() || `Update ${activePath}` : undefined,
      })
      if (commitMode === 'commit') {
        setOriginalContent(editorContent)
        if (res.content_sha) setFileSha(res.content_sha)
        setNotice({
          text: `Committed "${activePath}" to branch "${res.branch || selectedBranch}".`,
          url: res.html_url,
        })
      } else {
        setNotice({
          text: `Opened Pull Request #${res.pr_number ?? ''} (${res.branch ?? 'fix branch'}).`,
          url: res.pr_url || res.html_url,
        })
      }
    } catch (cause) {
      setError(extractError(cause, 'Unable to push changes to GitHub.'))
    } finally {
      setCommitting(false)
    }
  }

  const handleEditorKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Tab') return
    event.preventDefault()
    const target = event.currentTarget
    const start = target.selectionStart
    const end = target.selectionEnd
    const next = `${editorContent.slice(0, start)}  ${editorContent.slice(end)}`
    setEditorContent(next)
    window.requestAnimationFrame(() => {
      target.selectionStart = start + 2
      target.selectionEnd = start + 2
    })
  }

  const lineCount = useMemo(() => editorContent.split('\n').length, [editorContent])

  return (
    <div className="page-content">
      <div className="page-title-row">
        <div>
          <span className="eyebrow">Code Studio &amp; Mini IDE</span>
          <h2>GitHub Source Editor &amp; AI Security Advisor</h2>
          <p>
            Import your full repository, edit files directly or via AI assistant, inspect vulnerable lines with stronger alternatives, and commit or open PRs.
          </p>
        </div>
        <div className="studio-header-actions">
          {repoName && (
            <span className="state-badge">
              <FolderGit2 size={13} /> {repoName}
            </span>
          )}
          <div className="branch-select-wrap">
            <GitBranch size={14} />
            <select
              aria-label="Select GitHub branch"
              value={selectedBranch}
              onChange={(e) => handleBranchChange(e.target.value)}
              disabled={!configured || branches.length === 0}
            >
              {branches.length === 0 ? (
                <option value="">No branches</option>
              ) : (
                branches.map((br) => (
                  <option key={br.name} value={br.name}>
                    {br.name}
                  </option>
                ))
              )}
            </select>
          </div>
          <button
            className="action-button secondary"
            type="button"
            onClick={() => void loadTree(selectedBranch)}
            disabled={treeLoading || !configured}
          >
            <RefreshCw size={14} className={treeLoading ? 'spinning' : ''} /> Reload Repo
          </button>
        </div>
      </div>

      {!configured && (
        <div className="panel studio-setup-banner">
          <div className="studio-banner-content">
            <AlertTriangle size={18} />
            <div>
              <strong>GitHub repository not configured</strong>
              <p>Connect your GitHub Personal Access Token (`repo` scope) and repository (`owner/repo`) to browse and edit source code.</p>
            </div>
          </div>
          <Link className="action-button" to="/setup">
            Configure GitHub Keys
          </Link>
        </div>
      )}

      {error && (
        <div className="data-error" role="alert">
          {error}
        </div>
      )}

      {notice && (
        <div className="success-banner studio-notice">
          <div className="studio-notice-left">
            <Check size={15} />
            <span>{notice.text}</span>
          </div>
          {notice.url && (
            <a className="action-button secondary compact" href={notice.url} target="_blank" rel="noreferrer">
              View on GitHub <ExternalLink size={12} />
            </a>
          )}
        </div>
      )}

      <div className="studio-workbench">
        <aside className="panel studio-explorer">
          <div className="panel-header">
            <div>
              <span className="eyebrow">Repository Tree</span>
              <h3>{files.length} files{treeTruncated ? '+' : ''}</h3>
            </div>
            {allFolderPaths.length > 0 && !fileFilter.trim() ? (
              <button
                className="action-button secondary compact"
                type="button"
                onClick={toggleAllFolders}
                title={anyExpanded ? 'Collapse all folders' : 'Expand all folders'}
              >
                {anyExpanded ? 'Collapse' : 'Expand'}
              </button>
            ) : (
              <Code2 size={16} />
            )}
          </div>
          <div className="studio-search-box">
            <Search size={14} />
            <input
              type="search"
              placeholder="Filter files (e.g. src/ or .py)..."
              value={fileFilter}
              onChange={(e) => setFileFilter(e.target.value)}
            />
          </div>
          <div className="studio-file-list" role="tree" aria-label="Repository files by folder">
            {treeLoading ? (
              <div className="studio-empty">
                <LoaderCircle size={16} className="spinning" /> Loading repository tree...
              </div>
            ) : filteredFiles.length === 0 ? (
              <div className="studio-empty">No matching source files found.</div>
            ) : (
              <FileTreeBranch
                node={fileTree}
                depth={0}
                expandedFolders={expandedFolders}
                forceExpand={Boolean(fileFilter.trim())}
                activePath={activePath}
                isDirty={isDirty}
                onToggleFolder={toggleFolder}
                onOpenFile={(filePath) => void openFile(filePath, selectedBranch)}
              />
            )}
          </div>
        </aside>

        <section className="panel studio-editor-pane">
          <div className="studio-editor-toolbar">
            <div className="studio-active-file">
              <strong>{activePath || 'Select a file from the repository'}</strong>
              {isDirty && <span className="status-pill tone-warning">Unsaved edits</span>}
              {analysis && (
                <span className={`status-pill ${analysis.issues.length ? 'tone-warning' : 'tone-healthy'}`}>
                  {analysis.issues.length} finding{analysis.issues.length === 1 ? '' : 's'}
                </span>
              )}
            </div>
            <div className="studio-toolbar-buttons">
              {fileUrl && (
                <a className="action-button secondary compact" href={fileUrl} target="_blank" rel="noreferrer">
                  GitHub <ExternalLink size={12} />
                </a>
              )}
              {activePath && (
                <>
                  <button
                    className="action-button secondary compact"
                    type="button"
                    onClick={() => setViewMode((m) => (m === 'edit' ? 'annotated' : 'edit'))}
                  >
                    {viewMode === 'edit' ? 'Annotated Lines' : 'Edit Mode'}
                  </button>
                  <button
                    className="action-button secondary compact"
                    type="button"
                    onClick={() => {
                      setEditorContent(originalContent)
                      setNotice(null)
                    }}
                    disabled={!isDirty}
                  >
                    <RotateCcw size={13} /> Revert
                  </button>
                  <button
                    className="action-button compact"
                    type="button"
                    onClick={() => void handleAnalyze()}
                    disabled={analyzing}
                  >
                    {analyzing ? <LoaderCircle size={13} className="spinning" /> : <ShieldAlert size={13} />}
                    {analyzing ? 'Scanning…' : 'Scan Vulnerabilities'}
                  </button>
                </>
              )}
            </div>
          </div>

          {fileLoading ? (
            <div className="state-card">
              <LoaderCircle className="spinning" size={18} /> Loading file from GitHub…
            </div>
          ) : !activePath ? (
            <div className="studio-placeholder">
              <Code2 size={28} />
              <h3>Open any file to start editing</h3>
              <p>Browse files on the left, run AI vulnerability &amp; quality scanning, apply stronger alternatives, and push changes back to GitHub.</p>
            </div>
          ) : viewMode === 'annotated' ? (
            <div className="studio-annotated-view">
              {editorContent.split('\n').map((lineText, idx) => {
                const ln = idx + 1
                const lineIssues = flaggedLineMap.get(ln)
                const topSev = lineIssues?.[0]?.severity ?? ''
                return (
                  <div
                    key={ln}
                    className={`annotated-line${lineIssues ? ` flagged ${severityTone(topSev)}` : ''}`}
                  >
                    <span className="annotated-ln">{ln}</span>
                    <pre className="annotated-code">{lineText || ' '}</pre>
                    {lineIssues && (
                      <span className={`status-pill ${severityTone(topSev)}`}>
                        {lineIssues[0].title}
                      </span>
                    )}
                  </div>
                )
              })}
            </div>
          ) : (
            <div className="studio-code-area">
              <div className="code-gutter" aria-hidden="true">
                {Array.from({ length: lineCount }, (_, idx) => {
                  const ln = idx + 1
                  const flagged = flaggedLineMap.has(ln)
                  return (
                    <div key={ln} className={`gutter-ln${flagged ? ' flagged' : ''}`}>
                      {ln}
                    </div>
                  )
                })}
              </div>
              <textarea
                aria-label="Source code editor"
                className="code-textarea"
                spellCheck={false}
                value={editorContent}
                onChange={(e) => setEditorContent(e.target.value)}
                onKeyDown={handleEditorKeyDown}
              />
            </div>
          )}

          {activePath && (
            <div className="studio-commit-bar">
              <div className="segmented-toggle">
                <button
                  type="button"
                  className={commitMode === 'commit' ? 'active' : ''}
                  onClick={() => setCommitMode('commit')}
                >
                  <GitCommitHorizontal size={13} /> Commit to {selectedBranch || 'branch'}
                </button>
                <button
                  type="button"
                  className={commitMode === 'pr' ? 'active' : ''}
                  onClick={() => setCommitMode('pr')}
                >
                  <GitPullRequest size={13} /> Open Pull Request
                </button>
              </div>
              <input
                type="text"
                placeholder={commitMode === 'pr' ? 'Pull Request title...' : 'Commit message...'}
                value={commitMessage}
                onChange={(e) => setCommitMessage(e.target.value)}
              />
              {commitMode === 'pr' && (
                <input
                  type="text"
                  className="pr-branch-input"
                  placeholder="Optional PR branch name"
                  value={prBranch}
                  onChange={(e) => setPrBranch(e.target.value)}
                />
              )}
              <button
                className="action-button"
                type="button"
                onClick={() => void handleCommit()}
                disabled={committing || !isDirty}
                title={isDirty ? 'Push your edits to GitHub' : 'Make edits first to commit or open a PR'}
              >
                {committing ? <LoaderCircle size={14} className="spinning" /> : commitMode === 'pr' ? <GitPullRequest size={14} /> : <GitCommitHorizontal size={14} />}
                {committing ? 'Pushing…' : commitMode === 'pr' ? 'Create PR' : 'Commit & Push'}
              </button>
            </div>
          )}
        </section>

        <aside className="panel studio-advisor-pane">
          <div className="segmented-toggle full-width">
            <button
              type="button"
              className={rightTab === 'security' ? 'active' : ''}
              onClick={() => setRightTab('security')}
            >
              <ShieldAlert size={13} /> Vulnerabilities ({analysis?.issues.length ?? 0})
            </button>
            <button
              type="button"
              className={rightTab === 'assistant' ? 'active' : ''}
              onClick={() => setRightTab('assistant')}
            >
              <Bot size={13} /> AI Assistant
            </button>
          </div>

          {rightTab === 'security' ? (
            <div className="advisor-body">
              {!activePath ? (
                <div className="studio-empty">Open a file to scan for vulnerable lines, anti-patterns, and stronger alternatives.</div>
              ) : analyzing ? (
                <div className="studio-empty">
                  <LoaderCircle size={16} className="spinning" /> Running static &amp; AI security review…
                </div>
              ) : !analysis ? (
                <div className="studio-empty-cta">
                  <ShieldCheck size={24} />
                  <p>Inspect this file for SQL/XSS injection, hardcoded secrets, insecure subprocess calls, and code quality issues.</p>
                  <button className="action-button" type="button" onClick={() => void handleAnalyze()}>
                    <ShieldAlert size={14} /> Run Security &amp; Quality Scan
                  </button>
                </div>
              ) : (
                <>
                  <div className="analysis-summary-card">
                    <div className="analysis-score-row">
                      <strong>Quality Score</strong>
                      <span className={`status-pill ${(analysis.score ?? 100) >= 80 ? 'tone-healthy' : (analysis.score ?? 100) >= 55 ? 'tone-warning' : 'tone-critical'}`}>
                        {analysis.score ?? 0} / 100
                      </span>
                    </div>
                    <p>{analysis.summary}</p>
                    {analysis.patched_content && analysis.patched_content !== editorContent && (
                      <button className="action-button compact" type="button" onClick={applyFullPatch}>
                        <Wand2 size={13} /> Apply Full AI Patch
                      </button>
                    )}
                  </div>

                  {analysis.issues.length === 0 ? (
                    <div className="success-banner">
                      <ShieldCheck size={15} />
                      <span>No vulnerable patterns or critical issues detected.</span>
                    </div>
                  ) : (
                    <div className="issues-list">
                      {analysis.issues.map((issue, idx) => {
                        const lnStart = issue.line ?? issue.line_start ?? 1
                        const lnEnd = issue.end_line ?? issue.line_end ?? lnStart
                        const vuln = issue.vulnerable_code ?? issue.vulnerable_snippet ?? ''
                        const strong = issue.stronger_alternative || issue.replacement_line || issue.fixed_code || ''
                        return (
                          <article key={issue.id ?? `${lnStart}-${idx}`} className="issue-card">
                            <div className="issue-card-head">
                              <span className={`status-pill ${severityTone(issue.severity)}`}>{issue.severity}</span>
                              <span className="state-badge">Line {lnEnd > lnStart ? `${lnStart}-${lnEnd}` : lnStart}</span>
                              {issue.category && <span className="muted-tag">{issue.category}</span>}
                            </div>
                            <h4>{issue.title}</h4>
                            <p>{issue.explanation}</p>
                            {vuln && (
                              <div className="code-diff-block bad">
                                <small>Vulnerable / Weak Line</small>
                                <pre>{vuln}</pre>
                              </div>
                            )}
                            {strong && (
                              <div className="code-diff-block good">
                                <small>Stronger Alternative</small>
                                <pre>{strong}</pre>
                              </div>
                            )}
                            {(issue.replacement_line || issue.fixed_code || issue.stronger_alternative) && (
                              <div className="issue-card-actions">
                                <button
                                  className="action-button secondary compact"
                                  type="button"
                                  onClick={() => applyIssueFix(issue)}
                                >
                                  <Wand2 size={12} /> Apply Fix to Editor
                                </button>
                              </div>
                            )}
                          </article>
                        )
                      })}
                    </div>
                  )}
                </>
              )}
            </div>
          ) : (
            <div className="advisor-body agent-shell">
              <div className="agent-context-bar">
                <div className="agent-context-title">
                  <Bot size={14} className="agent-accent-icon" />
                  <span>Code Agent</span>
                  <span className="agent-file-tag" title={activePath || undefined}>
                    {activePath ? activePath.split('/').pop() : 'No file selected'}
                  </span>
                </div>
                <div className="agent-context-actions">
                  <span className={`agent-state-dot ${assisting ? 'thinking' : activePath ? 'ready' : 'idle'}`}>
                    {assisting ? 'Thinking…' : activePath ? 'Ready' : 'Idle'}
                  </span>
                  {agentTurns.length > 0 && (
                    <button
                      type="button"
                      className="agent-clear-btn"
                      onClick={() => setAgentTurns([])}
                      title="Clear conversation"
                    >
                      <Trash2 size={11} /> Clear
                    </button>
                  )}
                </div>
              </div>

              {agentTurns.length > 0 && (
                <div className="agent-quick-strip" aria-label="Quick prompts">
                  {QUICK_AGENT_ACTIONS.map(({ label, shortLabel, prompt, icon: ActionIcon }) => (
                    <button
                      key={label}
                      type="button"
                      className="agent-quick-pill"
                      onClick={() => void handleAssist(prompt)}
                      disabled={!activePath || assisting}
                      title={prompt}
                    >
                      <ActionIcon size={12} />
                      <span>{shortLabel}</span>
                    </button>
                  ))}
                </div>
              )}

              <div className="agent-timeline" ref={timelineRef}>
                {agentTurns.length === 0 ? (
                  <div className="agent-empty-state">
                    <div className="agent-welcome-card">
                      <div className="agent-welcome-head">
                        <Sparkles size={15} className="agent-accent-icon" />
                        <strong>{activePath ? `Ready on ${activePath.split('/').pop()}` : 'Select a file to begin'}</strong>
                      </div>
                      <p>
                        {activePath
                          ? `Ask anything about ${activePath} (${lineCount} lines) or request targeted edits and security hardening.`
                          : 'Pick a file from the Repository Tree on the left. AI replies and code diffs appear here cleanly before touching your repo.'}
                      </p>
                    </div>
                    <div className="agent-quick-list">
                      <span className="agent-quick-heading">Quick actions</span>
                      {QUICK_AGENT_ACTIONS.map(({ label, prompt, icon: ActionIcon }) => (
                        <button
                          key={label}
                          type="button"
                          className="agent-starter-btn"
                          onClick={() => void handleAssist(prompt)}
                          disabled={!activePath || assisting}
                        >
                          <span className="agent-quick-icon"><ActionIcon size={13} /></span>
                          <span className="agent-starter-text">
                            <strong>{label}</strong>
                            <small>{prompt}</small>
                          </span>
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  agentTurns.map((turn) => {
                    const diff = turn.result?.updated_content
                      ? buildCompactLineDiff(turn.beforeContent, turn.result.updated_content)
                      : null
                    const hasEdits = Boolean(diff?.hasChanges)
                    const mode = agentViewMode[turn.id] ?? 'diff'
                    return (
                      <div key={turn.id} className="agent-turn">
                        <div className="agent-user-bubble">
                          <div className="agent-bubble-meta">
                            <span>You · {turn.targetPath.split('/').pop()}</span>
                            <time>{turn.createdAt}</time>
                          </div>
                          <p>{turn.prompt}</p>
                        </div>

                        {turn.error ? (
                          <div className="data-error">{turn.error}</div>
                        ) : !turn.result ? (
                          <div className="agent-thinking-card">
                            <LoaderCircle size={14} className="spinning" />
                            <span>Analyzing {turn.targetPath.split('/').pop()}…</span>
                          </div>
                        ) : (
                          <div className="agent-reply-card">
                            <div className="agent-reply-head">
                              <div className="issue-card-head">
                                <span className="agent-model-badge">{turn.result.model || 'Code Agent'}</span>
                                {hasEdits && diff && (
                                  <span className="agent-diff-stats">
                                    <em className="add">+{diff.added}</em>
                                    <em className="del">-{diff.removed}</em>
                                  </span>
                                )}
                              </div>
                              {hasEdits && (
                                <div className="agent-view-tabs">
                                  <button
                                    type="button"
                                    className={mode === 'diff' ? 'active' : ''}
                                    onClick={() => setAgentViewMode((p) => ({ ...p, [turn.id]: 'diff' }))}
                                  >
                                    Diff
                                  </button>
                                  <button
                                    type="button"
                                    className={mode === 'full' ? 'active' : ''}
                                    onClick={() => setAgentViewMode((p) => ({ ...p, [turn.id]: 'full' }))}
                                  >
                                    Code
                                  </button>
                                </div>
                              )}
                            </div>

                            <p className="agent-reply-summary">{turn.result.summary || turn.result.explanation}</p>

                            {turn.result.changes_summary && turn.result.changes_summary.length > 0 && (
                              <ul className="agent-change-bullets">
                                {turn.result.changes_summary.map((item, idx) => (
                                  <li key={idx}>{item}</li>
                                ))}
                              </ul>
                            )}

                            {hasEdits && turn.result.updated_content && (
                              mode === 'diff' && diff ? (
                                <div className="agent-diff-viewer">
                                  {diff.lines.slice(0, 120).map((dl, idx) => (
                                    <div key={idx} className={`agent-diff-line ${dl.kind}`}>
                                      <span className="diff-sigil">{dl.kind === 'add' ? '+' : dl.kind === 'del' ? '-' : ' '}</span>
                                      <span>{dl.text || ' '}</span>
                                    </div>
                                  ))}
                                </div>
                              ) : (
                                <pre className="assist-code-preview">{turn.result.updated_content}</pre>
                              )
                            )}

                            {hasEdits && turn.result.updated_content && (
                              <div className="agent-reply-actions">
                                {turn.applied ? (
                                  <>
                                    <span className="status-pill tone-healthy">
                                      <Check size={11} /> Applied
                                    </span>
                                    <button
                                      className="action-button secondary compact"
                                      type="button"
                                      onClick={() => revertAgentTurn(turn)}
                                    >
                                      <Undo2 size={12} /> Revert
                                    </button>
                                  </>
                                ) : (
                                  <button
                                    className="action-button compact"
                                    type="button"
                                    onClick={() => applyAgentTurn(turn)}
                                  >
                                    <Check size={12} /> Apply to Editor
                                  </button>
                                )}
                                <button
                                  className="action-button secondary compact"
                                  type="button"
                                  onClick={() => void copyTurnCode(turn.id, turn.result?.updated_content ?? '')}
                                  title="Copy proposed file contents"
                                >
                                  {copiedTurnId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                                  {copiedTurnId === turn.id ? 'Copied' : 'Copy'}
                                </button>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })
                )}
              </div>

              <div className="agent-composer">
                <textarea
                  id="ai-code-instruction"
                  aria-label="Ask AI Assistant"
                  rows={2}
                  placeholder={activePath ? `Ask or request an edit on ${activePath.split('/').pop()}…` : 'Select a file from the left tree first…'}
                  value={aiInstruction}
                  onChange={(e) => setAiInstruction(e.target.value)}
                  onKeyDown={handlePromptKeyDown}
                  disabled={!activePath}
                />
                <div className="agent-composer-footer">
                  <small>Ctrl+Enter to send</small>
                  <button
                    className="action-button compact"
                    type="button"
                    onClick={() => void handleAssist()}
                    disabled={!activePath || assisting || !aiInstruction.trim()}
                  >
                    {assisting ? <LoaderCircle size={13} className="spinning" /> : <SendHorizontal size={13} />}
                    {assisting ? 'Sending…' : 'Send'}
                  </button>
                </div>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}
