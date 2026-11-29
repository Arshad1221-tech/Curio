import { useEffect, useState } from 'react'
import { useToast } from '../contexts/ToastContext'
import { collections as collectionsApi } from '../services/api'
import { Field } from './Fields'
import Modal from './Modal'

/** Create (POST /collections) or edit (POST /collections/{id}/edit) a collection. */
export default function CollectionFormModal({ open, collection, onClose, onSaved }) {
  const [values, setValues] = useState({ name: '', description: '' })
  const [errors, setErrors] = useState({})
  const [busy, setBusy] = useState(false)
  const toast = useToast()
  const editing = Boolean(collection)

  useEffect(() => {
    if (open) {
      setValues({ name: collection?.name || '', description: collection?.description || '' })
      setErrors({})
    }
  }, [open, collection])

  async function submit(event) {
    event.preventDefault()
    if (!values.name.trim()) {
      setErrors({ name: 'Give your collection a name' })
      return
    }
    setBusy(true)
    setErrors({})
    try {
      let id = collection?.id
      if (editing) await collectionsApi.update(id, values)
      else id = await collectionsApi.create(values)
      toast(editing ? 'Collection updated' : `Collection “${values.name.trim()}” created`)
      onSaved?.(id)
      onClose()
    } catch (error) {
      setErrors({ ...error.fields, __all__: Object.keys(error.fields || {}).length ? '' : error.message })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open}
      title={editing ? 'Edit collection' : 'New collection'}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="collection-form" className="btn btn-primary" disabled={busy}>
            {busy && <span className="spinner" />} {editing ? 'Save changes' : 'Create collection'}
          </button>
        </>
      }
    >
      <form id="collection-form" onSubmit={submit} style={{ display: 'grid', gap: 16 }} noValidate>
        {errors.__all__ && <div className="alert alert-error">{errors.__all__}</div>}
        <Field label="Name" error={errors.name}>
          {(props) => (
            <input
              {...props}
              className="input"
              maxLength={100}
              value={values.name}
              autoFocus
              placeholder="e.g. Cosy winter reads"
              onChange={(e) => setValues((v) => ({ ...v, name: e.target.value }))}
            />
          )}
        </Field>
        <Field label="Description (optional)" error={errors.description}>
          {(props) => (
            <textarea
              {...props}
              className="textarea"
              maxLength={1000}
              value={values.description}
              onChange={(e) => setValues((v) => ({ ...v, description: e.target.value }))}
            />
          )}
        </Field>
      </form>
    </Modal>
  )
}
