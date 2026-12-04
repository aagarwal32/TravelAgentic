import { MotionConfig } from 'motion/react'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { emailActionFromPath } from './auth.ts'
import { EmailActionPage } from './EmailActionPage.tsx'

const action = emailActionFromPath(location.pathname)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* Reduced-motion users get instant changes instead of movement (layout morphs included) */}
    <MotionConfig reducedMotion="user">
      {action ? <EmailActionPage action={action} /> : <App />}
    </MotionConfig>
  </StrictMode>,
)
