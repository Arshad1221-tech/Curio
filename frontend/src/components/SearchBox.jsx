import { Search } from 'lucide-react'
import { forwardRef } from 'react'

const SearchBox = forwardRef(function SearchBox({ value, onChange, onSubmit, placeholder = 'Search…', label = 'Search', shortcut = true }, ref) {
  return (
    <form
      className="searchbox"
      role="search"
      onSubmit={(e) => {
        e.preventDefault()
        onSubmit?.(value)
      }}
    >
      <Search className="searchbox-icon" size={18} aria-hidden="true" />
      <input ref={ref} className="input" type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={label} />
      {shortcut && (
        <span className="kbd" aria-hidden="true">
          <kbd>Ctrl</kbd>
          <kbd>K</kbd>
        </span>
      )}
    </form>
  )
})

export default SearchBox
