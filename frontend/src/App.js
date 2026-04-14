import { useRef, useState } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { AuthProvider } from './hooks/useAuth';
import Sidebar from './components/Sidebar';
import ChatPage from './pages/Chat';
import AuthPage from './pages/Auth';
import './styles/variables.css';
import './App.css';

export default function App() {
    const chatRef = useRef(null);
    const [sidebarOpen, setSidebarOpen] = useState(false);

    const handleNewChat = () => {
        chatRef.current?.reset();
    };

    const handleLoadConversation = (messages, convId) => {
        chatRef.current?.loadConversation(messages, convId);
    };

    return (
        <BrowserRouter>
            <AuthProvider>
                <div className="app">
                    <Sidebar
                        onNewChat={handleNewChat}
                        onLoadConversation={handleLoadConversation}
                        isOpen={sidebarOpen}
                        onClose={() => setSidebarOpen(false)}
                    />
                    <main className="main">
                        <div className="topbar">
                            <button className="icon-btn" onClick={() => setSidebarOpen(true)} aria-label="Open menu">
                                <svg viewBox="0 0 24 24"><line x1="3" y1="6" x2="21" y2="6" /><line x1="3" y1="12" x2="21" y2="12" /><line x1="3" y1="18" x2="21" y2="18" /></svg>
                            </button>
                            <div className="topbar-brand">
                                <span className="sidebar-brand-dot" />
                                Intension
                            </div>
                            <span style={{ width: 36 }} />
                        </div>
                        <Routes>
                            <Route path="/" element={<ChatPage chatRef={chatRef} />} />
                            <Route path="/auth" element={<AuthPage />} />
                        </Routes>
                    </main>
                </div>
            </AuthProvider>
        </BrowserRouter>
    );
}
