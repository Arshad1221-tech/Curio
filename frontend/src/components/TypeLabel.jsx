import { typeMeta } from '../utils/media'

export default function TypeLabel({ type, children }) {
  const meta = typeMeta(type)
  const Icon = meta.icon
  return (
    <span className="type-label">
      <Icon size={13} aria-hidden="true" />
      {children ?? meta.label}
    </span>
  )
}
