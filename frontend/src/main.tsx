import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { onPlatform, platformSession } from './services/platformTransport'

// On a fresh direct link the common shell obtains the local session first.
if (!onPlatform() || platformSession()) createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
