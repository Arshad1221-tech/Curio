import { Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useLibrary } from '../contexts/LibraryContext'
import { useDebounce } from '../hooks/useDebounce'
import { useToast } from '../contexts/ToastContext'
import { items as itemsApi, metadata } from '../services/api'
import { itemToForm, LOOKUP_TYPES, MEDIA_TYPES, STATUSES, typeMeta } from '../utils/media'
import { Field } from './Fields'
import Modal from './Modal'
import Poster from './Poster'
import { SkeletonLines } from './States'
import { StarInput } from './Stars'

const SOURCE_NAMES = { book: 'Google Books', movie: 'TMDB', tv: 'TMDB', song: 'iTunes', album: 'iTunes' }
const SEARCH_NOUNS = { book: 'books', movie: 'movies', tv: 'TV shows', song: 'songs', album: 'albums' }
const LOOKUP_FIELDS = ['title', 'creator', 'release_year', 'description', 'genres', 'image_url', 'external_source', 'external_id', 'external_url', 'keywords']

function fromResult(result) {
  return {
    title: result.title || '',
    creator: result.creator || '',
    release_year: result.release_year || '',
    description: result.description || '',
    genres: (result.genres || []).join(', '),
    image_url: result.image_url || '',
    external_source: result.source || 'manual',
    external_id: result.external_id || '',
    external_url: result.external_url || '',
    keywords: (result.keywords || []).join(', '),
  }
}

/**
 * Add (POST /items/new) or edit (POST /items/{id}/edit) an item.
 * Editing starts from the server's own form values so nothing is lost.
 */
export default function ItemFormModal({ open, itemId = null, initial = null, defaultStatus = 'completed', defaultCollectionId = null, onClose, onSaved }) {
  const { collections, refresh } = useLibrary()
  const toast = useToast()
  const editing = itemId != null
  const [values, setValues] = useState(itemToForm())
  const [collectionIds, setCollectionIds] = useState([])
  const [errors, setErrors] = useState({})
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [lookup, setLookup] = useState({ query: '', results: [], status: 'idle', message: '' })
  const selection = useRef(0)
  const searchSeq = useRef(0)
  const lastSearch = useRef('')
  const [typed, setTyped] = useState(false)
  const debouncedQuery = useDebounce(lookup.query, 400)

  useEffect(() => {
    if (!open) return
    searchSeq.current++
    lastSearch.current = ''
    setTyped(false)
    setErrors({})
    setLookup({ query: initial?.title || '', results: [], status: 'idle', message: '' })
    if (editing) {
      setLoading(true)
      itemsApi
        .editValues(itemId)
        .then((current) => {
          setValues({ ...itemToForm(), ...current, is_favourite: Boolean(current.is_favourite) })
          setCollectionIds(current.collection_ids || [])
          setLookup((l) => ({ ...l, query: current.title || '' }))
        })
        .catch((error) => setErrors({ __all__: error.message }))
        .finally(() => setLoading(false))
    } else {
      setValues({ ...itemToForm(initial || {}), status: initial?.status || defaultStatus })
      setCollectionIds(defaultCollectionId ? [Number(defaultCollectionId)] : [])
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, itemId])

  const set = (name) => (event) => {
    const value = event?.target ? (event.target.type === 'checkbox' ? event.target.checked : event.target.value) : event
    setValues((v) => ({ ...v, [name]: value }))
  }

  // Search automatically once the user pauses typing, and again when they switch type.
  useEffect(() => {
    if (open && typed) runLookup(null, true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedQuery, values.media_type, typed])

  async function runLookup(event, auto = false) {
    event?.preventDefault?.()
    const query = lookup.query.trim()
    const key = `${values.media_type}|${query.toLowerCase()}`
    if (auto && key === lastSearch.current) return // Enter already ran this exact search
    const mine = ++searchSeq.current
    lastSearch.current = key
    if (!LOOKUP_TYPES.includes(values.media_type)) {
      setLookup((l) => ({ ...l, status: 'idle', results: [], message: '' }))
      return
    }
    if (query.length < 2) {
      setLookup((l) => (auto ? { ...l, status: 'idle', results: [], message: '' } : { ...l, status: 'error', message: 'Type at least two characters to search.' }))
      return
    }
    setLookup((l) => ({ ...l, status: 'loading', message: `Searching ${SOURCE_NAMES[values.media_type]}…` }))
    try {
      const data = await metadata.search(values.media_type, query)
      if (mine !== searchSeq.current) return
      setLookup((l) => ({
        ...l,
        status: 'done',
        results: data.results,
        message: data.results.length ? `${data.results.length} results from ${SOURCE_NAMES[values.media_type]}` : 'No matches found. Try other words, or enter the details yourself.',
      }))
    } catch (error) {
      if (mine === searchSeq.current) setLookup((l) => ({ ...l, status: 'error', results: [], message: error.message }))
    }
  }

  async function chooseResult(result) {
    const mine = ++selection.current
    setValues((v) => ({ ...v, ...fromResult(result) }))
    setLookup((l) => ({ ...l, chosen: result.external_id, message: `Filled in from ${SOURCE_NAMES[result.media_type]}. Fetching more details…` }))
    try {
      const detailed = await metadata.details(result.media_type, result.source, result.external_id)
      if (mine !== selection.current) return
      const extra = fromResult(detailed)
      setValues((v) => {
        const next = { ...v }
        LOOKUP_FIELDS.forEach((key) => {
          if (extra[key]) next[key] = extra[key]
        })
        return next
      })
      setLookup((l) => ({ ...l, message: 'Details filled in — add your rating, tags and notes.' }))
    } catch (error) {
      if (mine === selection.current) setLookup((l) => ({ ...l, message: `Basic details filled in (${error.message})` }))
    }
  }

  async function submit(event) {
    event.preventDefault()
    if (!values.title.trim()) {
      setErrors({ title: 'Title is required' })
      return
    }
    setBusy(true)
    setErrors({})
    const fields = { ...values, collection_ids: collectionIds }
    try {
      let id = itemId
      if (editing) await itemsApi.save(itemId, fields)
      else id = await itemsApi.create(fields)
      toast(editing ? `Saved changes to “${values.title.trim()}”` : `“${values.title.trim()}” was added`)
      refresh().catch(() => {})
      onSaved?.(id)
      onClose()
    } catch (error) {
      const fieldErrors = error.fields || {}
      setErrors({ ...fieldErrors, __all__: error.message })
    } finally {
      setBusy(false)
    }
  }

  const meta = typeMeta(values.media_type)
  const canLookup = LOOKUP_TYPES.includes(values.media_type)

  return (
    <Modal
      open={open}
      wide
      title={editing ? 'Edit item' : 'Add to your library'}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="item-form" className="btn btn-primary" disabled={busy || loading}>
            {busy && <span className="spinner" />} {editing ? 'Save changes' : 'Add item'}
          </button>
        </>
      }
    >
      {loading ? (
        <SkeletonLines lines={6} />
      ) : (
        <form id="item-form" onSubmit={submit} noValidate className="item-form">
          {errors.__all__ && <div className="alert alert-error">{errors.__all__}</div>}

          <div className="item-form-grid">
            <Field label="What are you adding?" error={errors.media_type}>
              {(props) => (
                <select
                  {...props}
                  className="select"
                  value={values.media_type}
                  onChange={(e) => {
                    setValues((v) => ({ ...v, media_type: e.target.value }))
                    setTyped(true)
                  }}
                >
                  {Object.entries(MEDIA_TYPES).map(([key, m]) => (
                    <option key={key} value={key}>
                      {m.label}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <div className="lookup">
              <span className="field-label">Find it online {canLookup && <span className="muted">· {SOURCE_NAMES[values.media_type]}</span>}</span>
              {canLookup ? (
                <div style={{ display: 'flex', gap: 8 }}>
                  <input
                    className="input"
                    value={lookup.query}
                    placeholder={`Search ${SEARCH_NOUNS[values.media_type]} by title…`}
                    aria-label="Search online by title"
                    autoComplete="off"
                    onChange={(e) => {
                      setLookup((l) => ({ ...l, query: e.target.value }))
                      setTyped(true)
                    }}
                    onKeyDown={(e) => e.key === 'Enter' && runLookup(e)}
                  />
                  <button type="button" className="btn btn-outline" onClick={runLookup} disabled={lookup.status === 'loading'}>
                    {lookup.status === 'loading' ? <span className="spinner" /> : <Search size={16} />} Search
                  </button>
                </div>
              ) : (
                <span className="field-hint">Online lookup isn’t available for “Other” items — fill in the details below.</span>
              )}
            </div>
          </div>

          {(lookup.message || lookup.results.length > 0) && (
            <div className="lookup-panel">
              {lookup.message && (
                <p className={lookup.status === 'error' ? 'field-error' : 'field-hint'} role="status">
                  {lookup.message}
                </p>
              )}
              {lookup.results.length > 0 && (
                <div className="lookup-results">
                  {lookup.results.map((result) => (
                    <button
                      type="button"
                      key={`${result.source}-${result.external_id}`}
                      className={`lookup-result${lookup.chosen === result.external_id ? ' is-selected' : ''}`}
                      onClick={() => chooseResult(result)}
                    >
                      <Poster item={result} />
                      <span>
                        <strong>{result.title}</strong>
                        <small>{[result.creator, result.release_year].filter(Boolean).join(' · ') || ' '}</small>
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="item-form-grid">
            <Field label="Title" error={errors.title} className="span-2">
              {(props) => <input {...props} className="input" maxLength={255} value={values.title} onChange={set('title')} required />}
            </Field>
            <Field label={meta.creator} error={errors.creator}>
              {(props) => <input {...props} className="input" maxLength={255} value={values.creator} onChange={set('creator')} />}
            </Field>
            <Field label="Year" error={errors.release_year}>
              {(props) => <input {...props} className="input" type="number" min={1000} max={2100} inputMode="numeric" value={values.release_year} onChange={set('release_year')} />}
            </Field>
            <Field label="Genres" hint="Separate with commas — genres power your recommendations." error={errors.genres} className="span-2">
              {(props) => <input {...props} className="input" value={values.genres} placeholder="e.g. Science Fiction, Drama" onChange={set('genres')} />}
            </Field>
            <Field label="Description" error={errors.description} className="span-2">
              {(props) => <textarea {...props} className="textarea" maxLength={5000} value={values.description} onChange={set('description')} />}
            </Field>
            <div className="field">
              <span className="field-label">Your rating</span>
              <StarInput value={values.rating} onChange={(rating) => setValues((v) => ({ ...v, rating }))} />
              {errors.rating && <span className="field-error">{errors.rating}</span>}
            </div>
            <Field label="Status" error={errors.status}>
              {(props) => (
                <select {...props} className="select" value={values.status} onChange={set('status')}>
                  {Object.entries(STATUSES).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <label className="check span-2">
              <span className="switch">
                <input type="checkbox" checked={values.is_favourite} onChange={set('is_favourite')} />
              </span>
              Mark as a favourite
            </label>
            <Field label="Tags" hint="Personal labels, separated by commas." error={errors.tags} className="span-2">
              {(props) => <input {...props} className="input" value={values.tags} placeholder="e.g. comfort read, rewatch" onChange={set('tags')} />}
            </Field>
            <Field label="Personal notes" error={errors.notes} className="span-2">
              {(props) => <textarea {...props} className="textarea" maxLength={5000} value={values.notes} placeholder="Why do you love it?" onChange={set('notes')} />}
            </Field>
            <Field label="Cover image URL" error={errors.image_url} className="span-2">
              {(props) => <input {...props} className="input" type="url" maxLength={1000} value={values.image_url} placeholder="https://…" onChange={set('image_url')} />}
            </Field>
            {collections.length > 0 && (
              <fieldset className="span-2 collection-checks">
                <legend className="field-label">Collections</legend>
                {collections.map((collection) => (
                  <label key={collection.id} className="check">
                    <input
                      type="checkbox"
                      checked={collectionIds.includes(collection.id)}
                      onChange={(e) =>
                        setCollectionIds((ids) => (e.target.checked ? [...ids, collection.id] : ids.filter((id) => id !== collection.id)))
                      }
                    />
                    {collection.name}
                  </label>
                ))}
              </fieldset>
            )}
          </div>
        </form>
      )}
    </Modal>
  )
}
