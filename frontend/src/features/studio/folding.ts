import { createContext } from 'react'

/** Open/closed state for collapsible sections; only the studio panel provides it. */
type Folding = { isOpen: (title: string) => boolean; toggle: (title: string) => void }
export const SectionFolding = createContext<Folding | null>(null)
