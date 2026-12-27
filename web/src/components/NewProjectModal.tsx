import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent as ReactKeyboardEvent } from 'react'
import { createPortal } from 'react-dom'

import { errorMessage } from '../api/client'
import { readApiError } from '../api/projects'
import { useProject } from '../context/ProjectContext'
import { useToast } from './Toast'

/** 与后端 ProjectId 契约一致：`^[a-z][a-z0-9_-]{1,39}$`。 */
const PROJECT_ID_PATTERN = /^[a-z][a-z0-9_-]{1,39}$/
/** 与后端 ProjectCreate 契约一致（name 1..200，description <= 2000）。 */
const PROJECT_NAME_MAX = 200
const PROJECT_DESCRIPTION_MAX = 2000

interface FieldErrors {
  name?: string
  id?: string
  description?: string
  /** 非字段级错误（网络失败 / 后端校验等），显示在表单顶部。 */
  form?: string
}

/**
 * 由项目名称生成可编辑的 slug 草稿：
 * - 转小写、去重音、非 `[a-z0-9_-]` 字符折叠为 `-`
 * - 非小写字母开头时加 `p-` 前缀，截断到 40 位
 * - 单字符结果补 `1`，保证满足 `^[a-z][a-z0-9_-]{1,39}$`
 * 纯中文名会生成空串，由用户手动填写 ID。
 */
function slugifyProjectName(raw: string): string {
  const ascii = raw
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^-+/, '')
  if (!ascii) return ''
  const prefixed = /^[a-z]/.test(ascii) ? ascii : `p-${ascii.replace(/^[-_]+/, '')}`
  const trimmed = prefixed.slice(0, 40).replace(/[-_]+$/, '')
  return trimmed.length === 1 ? `${trimmed}1` : trimmed
}

interface NewProjectModalProps {
  /** 关闭弹窗（取消 / 关闭按钮 / Esc / 遮罩点击 / 创建成功后）；由父组件恢复触发器焦点。 */
  onClose: () => void
}

/**
 * 新建项目弹窗（v0.9）：真实调用 `POST /api/projects`。
 * - 字段：项目名称（必填）、项目 ID（必填 slug，自动生成可编辑）、描述（可选）
 * - 字段错误就地展示并聚焦出错项；重名与重复 ID 在客户端先校验，后端 409 映射回 ID 字段
 * - 提交中禁用关闭 / 重复提交；成功后自动切换为当前项目并 toast
 */
export function NewProjectModal({ onClose }: NewProjectModalProps) {
  const { projects, createProject } = useProject()
  const { toast } = useToast()

  const [name, setName] = useState('')
  const [id, setId] = useState('')
  const [description, setDescription] = useState('')
  const [idEdited, setIdEdited] = useState(false)
  const [errors, setErrors] = useState<FieldErrors>({})
  const [submitting, setSubmitting] = useState(false)

  const dialogRef = useRef<HTMLDivElement>(null)
  const nameRef = useRef<HTMLInputElement>(null)
  const idRef = useRef<HTMLInputElement>(null)
  const descRef = useRef<HTMLTextAreaElement>(null)
  const formErrorRef = useRef<HTMLDivElement>(null)

  // 打开即聚焦名称字段。
  useEffect(() => {
    nameRef.current?.focus()
  }, [])

  // 提交中禁止关闭，避免在途请求结果落到已关闭的弹窗上。
  const requestClose = () => {
    if (!submitting) onClose()
  }

  // Esc 关闭：挂在 document 上，焦点偶发不在 dialog 内时也能关闭。
  useEffect(() => {
    if (submitting) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onClose()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [submitting, onClose])

  const validate = (): FieldErrors => {
    const next: FieldErrors = {}
    const trimmedName = name.trim()
    const trimmedId = id.trim()
    const trimmedDescription = description.trim()

    if (!trimmedName) next.name = '请输入项目名称'
    else if (trimmedName.length > PROJECT_NAME_MAX) next.name = `项目名称最多 ${PROJECT_NAME_MAX} 个字符`
    else if (projects.some((project) => project.name.trim().toLowerCase() === trimmedName.toLowerCase())) {
      next.name = `已存在同名项目「${trimmedName}」，请换一个名称`
    }

    if (!trimmedId) next.id = '请输入项目 ID'
    else if (!PROJECT_ID_PATTERN.test(trimmedId)) {
      next.id = '项目 ID 需以小写字母开头，2–40 位，仅可包含小写字母、数字、- 和 _'
    } else if (projects.some((project) => project.id === trimmedId)) {
      next.id = `项目 ID「${trimmedId}」已存在，请换一个`
    }

    if (trimmedDescription.length > PROJECT_DESCRIPTION_MAX) {
      next.description = `描述最多 ${PROJECT_DESCRIPTION_MAX} 个字符`
    }
    return next
  }

  const handleNameChange = (value: string) => {
    setName(value)
    if (!idEdited) setId(slugifyProjectName(value))
    setErrors((prev) => ({
      ...prev,
      name: undefined,
      form: undefined,
      ...(idEdited ? {} : { id: undefined }),
    }))
  }

  const handleIdChange = (value: string) => {
    setId(value)
    setIdEdited(true)
    setErrors((prev) => ({ ...prev, id: undefined, form: undefined }))
  }

  const handleGenerateId = () => {
    setId(slugifyProjectName(name))
    setIdEdited(false)
    setErrors((prev) => ({ ...prev, id: undefined, form: undefined }))
    idRef.current?.focus()
  }

  const handleDescriptionChange = (value: string) => {
    setDescription(value)
    setErrors((prev) => ({ ...prev, description: undefined, form: undefined }))
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (submitting) return

    const nextErrors = validate()
    if (nextErrors.name || nextErrors.id || nextErrors.description) {
      setErrors(nextErrors)
      if (nextErrors.name) nameRef.current?.focus()
      else if (nextErrors.id) idRef.current?.focus()
      else descRef.current?.focus()
      return
    }

    const trimmedName = name.trim()
    const trimmedId = id.trim()
    const trimmedDescription = description.trim()

    setErrors({})
    setSubmitting(true)
    try {
      const created = await createProject({
        id: trimmedId,
        name: trimmedName,
        description: trimmedDescription ? trimmedDescription : null,
      })
      toast('ok', `已创建项目并切换项目上下文：${created.name}（数据页仍按各自项目选择/全量视图展示）`)
      onClose()
    } catch (err) {
      const info = readApiError(err)
      if (info.status === 409) {
        // 后端冲突：details = { resource: 'project', key: '<id>' }；以真实冲突 id 为准。
        const details = info.details
        const key =
          details !== null &&
          typeof details === 'object' &&
          'key' in details &&
          typeof (details as { key?: unknown }).key === 'string'
            ? (details as { key: string }).key
            : trimmedId
        setErrors({ id: `项目 ID「${key}」已存在，请换一个` })
        idRef.current?.focus()
      } else {
        setErrors({ form: `创建项目失败：${errorMessage(err)}` })
        // 非字段级错误：聚焦顶部错误提示，让读屏与键盘用户都能定位。
        window.requestAnimationFrame(() => formErrorRef.current?.focus())
      }
    } finally {
      setSubmitting(false)
    }
  }

  const handleDialogKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Tab') return
    const dialog = dialogRef.current
    if (!dialog) return
    const focusables = Array.from(
      dialog.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href], [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((element) => !element.hasAttribute('disabled'))
    if (focusables.length === 0) {
      event.preventDefault()
      return
    }
    const first = focusables[0]
    const last = focusables[focusables.length - 1]
    const active = document.activeElement
    const inside = active !== null && dialog.contains(active)
    if (event.shiftKey) {
      if (!inside || active === first) {
        event.preventDefault()
        last.focus()
      }
    } else if (!inside || active === last) {
      event.preventDefault()
      first.focus()
    }
  }

  return createPortal(
    <div
      className="tp-modal-mask"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) requestClose()
      }}
    >
      <div
        className="tp-modal"
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="tp-new-project-title"
        aria-describedby="tp-new-project-hint"
        onKeyDown={handleDialogKeyDown}
      >
        <div className="tp-modal-h">
          <div className="tp-modal-h-content">
            <h2 id="tp-new-project-title">新建项目</h2>
            <p className="tp-modal-sub" id="tp-new-project-hint">
              项目写入真实项目 API；创建后自动切换为当前上下文。数据页仍按各自项目选择 / 全量视图展示。
            </p>
          </div>
          <button
            type="button"
            className="tp-modal-x"
            aria-label="关闭新建项目"
            onClick={requestClose}
            disabled={submitting}
          >
            ×
          </button>
        </div>

        <form onSubmit={(event) => void handleSubmit(event)} noValidate aria-busy={submitting}>
          <div className="tp-modal-b">
            {errors.form ? (
              <div className="tp-form-error" role="alert" tabIndex={-1} ref={formErrorRef}>
                {errors.form}
              </div>
            ) : null}

            <div className="tp-field">
              <label className="tp-field-label" htmlFor="tp-new-project-name">
                项目名称 <span className="tp-req" aria-hidden="true">*</span>
              </label>
              <input
                id="tp-new-project-name"
                ref={nameRef}
                className={`tp-inp${errors.name ? ' is-invalid' : ''}`}
                value={name}
                onChange={(event) => handleNameChange(event.target.value)}
                maxLength={PROJECT_NAME_MAX}
                autoComplete="off"
                required
                aria-required="true"
                aria-invalid={errors.name ? true : undefined}
                aria-describedby={errors.name ? 'tp-new-project-name-err' : undefined}
                placeholder="例如 会员中心"
              />
              {errors.name ? (
                <div className="tp-field-error" id="tp-new-project-name-err" role="alert">
                  {errors.name}
                </div>
              ) : null}
            </div>

            <div className="tp-field">
              <div className="tp-field-head">
                <label className="tp-field-label" htmlFor="tp-new-project-id">
                  项目 ID <span className="tp-req" aria-hidden="true">*</span>
                </label>
                <button type="button" className="tp-linkbtn" onClick={handleGenerateId} disabled={submitting}>
                  由名称生成
                </button>
              </div>
              <input
                id="tp-new-project-id"
                ref={idRef}
                className={`tp-inp tp-mono${errors.id ? ' is-invalid' : ''}`}
                value={id}
                onChange={(event) => handleIdChange(event.target.value)}
                maxLength={40}
                autoComplete="off"
                autoCapitalize="off"
                autoCorrect="off"
                spellCheck={false}
                required
                aria-required="true"
                aria-invalid={errors.id ? true : undefined}
                aria-describedby={
                  errors.id ? 'tp-new-project-id-err tp-new-project-id-hint' : 'tp-new-project-id-hint'
                }
                placeholder="例如 member-center"
              />
              {errors.id ? (
                <div className="tp-field-error" id="tp-new-project-id-err" role="alert">
                  {errors.id}
                </div>
              ) : null}
              <div className="tp-field-hint" id="tp-new-project-id-hint">
                小写字母开头，2–40 位，仅可包含小写字母、数字、- 和 _；由名称自动生成（中文名需手动填写）。
              </div>
            </div>

            <div className="tp-field">
              <label className="tp-field-label" htmlFor="tp-new-project-description">
                描述 <span className="tp-field-optional">（可选）</span>
              </label>
              <textarea
                id="tp-new-project-description"
                ref={descRef}
                className={`tp-inp tp-textarea${errors.description ? ' is-invalid' : ''}`}
                value={description}
                onChange={(event) => handleDescriptionChange(event.target.value)}
                rows={2}
                maxLength={PROJECT_DESCRIPTION_MAX}
                aria-invalid={errors.description ? true : undefined}
                aria-describedby={errors.description ? 'tp-new-project-description-err' : undefined}
                placeholder="项目用途或范围（可选）"
              />
              {errors.description ? (
                <div className="tp-field-error" id="tp-new-project-description-err" role="alert">
                  {errors.description}
                </div>
              ) : null}
            </div>
          </div>

          <div className="tp-modal-f">
            <button type="button" className="btn" onClick={requestClose} disabled={submitting}>
              取消
            </button>
            <button type="submit" className="btn primary" disabled={submitting} aria-busy={submitting}>
              {submitting ? '创建中…' : '创建并切换'}
            </button>
          </div>
        </form>
      </div>
    </div>,
    document.body,
  )
}
