import './polyfills'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { WalletProvider } from '@txnlab/use-wallet-react'
import App from './App'
import { AppStateProvider } from './state/AppState'
import { createWalletManager } from './wallet/manager'
import { loadConfig, localRpcMap } from './lib/config'
import './index.css'

const manager = createWalletManager(localRpcMap(loadConfig()))

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <WalletProvider manager={manager}>
      <AppStateProvider>
        <App />
      </AppStateProvider>
    </WalletProvider>
  </StrictMode>,
)
