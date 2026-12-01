import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { emailActionFromPath } from './auth.ts'
import { EmailActionPage } from './EmailActionPage.tsx'

const action = emailActionFromPath(location.pathname)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {action ? <EmailActionPage action={action} /> : <App />}
  </StrictMode>,
)
