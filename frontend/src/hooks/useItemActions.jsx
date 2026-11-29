import { CheckCircle2, Clock, FolderPlus, Pencil, Trash2, Bookmark } from 'lucide-react'
import { useCallback, useState } from 'react'
import AddToCollectionModal from '../components/AddToCollectionModal'
import ConfirmDialog from '../components/ConfirmDialog'
import ItemFormModal from '../components/ItemFormModal'
import { useLibrary } from '../contexts/LibraryContext'
import { useToast } from '../contexts/ToastContext'
import { items as itemsApi } from '../services/api'
import { STATUSES } from '../utils/media'

/**
 * Shared item actions (favourite, status, edit, collections, delete) with
 * their dialogs, so every page behaves the same way.
 */
export function useItemActions({ onDeleted, onChanged } = {}) {
  const { patchItem, removeItemLocal, refresh } = useLibrary()
  const toast = useToast()
  const [editing, setEditing] = useState(null)
  const [collecting, setCollecting] = useState(null)
  const [deleting, setDeleting] = useState(null)

  const toggleFavourite = useCallback(
    async (item) => {
      patchItem(item.id, { is_favourite: !item.is_favourite })
      try {
        const result = await itemsApi.toggleFavourite(item.id)
        patchItem(item.id, { is_favourite: result.is_favourite })
        onChanged?.()
      } catch (error) {
        patchItem(item.id, { is_favourite: item.is_favourite })
        toast(error.message, 'error')
      }
    },
    [patchItem, toast, onChanged],
  )

  const setStatus = useCallback(
    async (item, status) => {
      const previous = item.status
      patchItem(item.id, { status })
      try {
        await itemsApi.update(item.id, { status })
        toast(`“${item.title}” marked as ${STATUSES[status].toLowerCase()}`)
        onChanged?.()
      } catch (error) {
        patchItem(item.id, { status: previous })
        toast(error.message, 'error')
      }
    },
    [patchItem, toast, onChanged],
  )

  const menuFor = useCallback(
    (item) => [
      { label: 'Edit details', icon: Pencil, onClick: () => setEditing(item) },
      { label: 'Add to collection', icon: FolderPlus, onClick: () => setCollecting([item.id]) },
      item.status !== 'wishlist' && { label: 'Move to wishlist', icon: Bookmark, onClick: () => setStatus(item, 'wishlist') },
      item.status !== 'in_progress' && { label: 'Mark in progress', icon: Clock, onClick: () => setStatus(item, 'in_progress') },
      item.status !== 'completed' && { label: 'Mark completed', icon: CheckCircle2, onClick: () => setStatus(item, 'completed') },
      { label: 'Delete', icon: Trash2, onClick: () => setDeleting(item), danger: true, separatorBefore: true },
    ],
    [setStatus],
  )

  const favouriteFor = useCallback((item) => ({ active: item.is_favourite, onToggle: () => toggleFavourite(item) }), [toggleFavourite])

  const modals = (
    <>
      <ItemFormModal
        open={Boolean(editing)}
        itemId={editing?.id ?? null}
        onClose={() => setEditing(null)}
        onSaved={() => onChanged?.()}
      />
      <AddToCollectionModal open={Boolean(collecting)} itemIds={collecting || []} onClose={() => setCollecting(null)} onDone={() => onChanged?.()} />
      <ConfirmDialog
        open={Boolean(deleting)}
        title="Delete item?"
        message={deleting ? `“${deleting.title}” will be removed from your library and all collections. This can’t be undone.` : ''}
        onClose={() => setDeleting(null)}
        onConfirm={async () => {
          await itemsApi.remove(deleting.id)
          removeItemLocal(deleting.id)
          toast(`“${deleting.title}” was deleted`)
          refresh().catch(() => {})
          onDeleted?.(deleting)
        }}
      />
    </>
  )

  return { menuFor, favouriteFor, toggleFavourite, setStatus, openEdit: setEditing, openCollections: setCollecting, openDelete: setDeleting, modals }
}
