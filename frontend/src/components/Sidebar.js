import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import useAuth from '../hooks/useAuth';
import './Sidebar.css';

const API_BASE = (process.env.REACT_APP_API_URL || "https://ukd45lve3kvj45tahklem6d67q0fbbxm.lambda-url.us-west-2.on.aws/api/chat").replace('/api/chat', '');

export default function Sidebar({ onNewChat, onLoadConversation, isOpen, onClose }) {
    const auth = useAuth();
    const navigate = useNavigate();
    const [conversations, setConversations] = useState([]);

    // Fetch conversations when user signs in
    useEffect(() => {
        if (!auth?.user) {
            setConversations([]);
            return;
        }
        fetchConversations();
    }, [auth?.user]);

    const fetchConversations = async () => {
        try {
            const token = await auth.getIdToken();
            if (!token) return;
            const res = await fetch(`${API_BASE}/api/conversations`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (res.ok) {
                const data = await res.json();
                setConversations(data.conversations || []);
            }
        } catch (e) {
            console.error("Failed to load conversations", e);
        }
    };

    const handleLoadConversation = async (convId) => {
        try {
            const token = await auth.getIdToken();
            const res = await fetch(`${API_BASE}/api/conversations/${convId}`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (res.ok) {
                const data = await res.json();
                onLoadConversation?.(data.messages, data.conversation_id);
            }
        } catch (e) {
            console.error("Failed to load conversation", e);
        }
        onClose();
    };

    return (
        <>
            <aside className={`sidebar ${isOpen ? 'open' : ''}`}>
                <div className="sidebar-brand">
                    <span className="sidebar-brand-dot" />
                    InTension
                </div>

                <button className="sidebar-btn primary" onClick={() => { onNewChat(); onClose(); }}>
                    <svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14" /></svg>
                    New chat
                </button>

                <div className="sidebar-section-label">Recent</div>
                {auth?.user && conversations.length > 0 ? (
                    conversations.map((c) => (
                        <button
                            key={c.id}
                            className="sidebar-btn"
                            onClick={() => handleLoadConversation(c.id)}
                            title={c.title}
                        >
                            <svg viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
                            <span className="sidebar-conv-title">{c.title || 'Untitled'}</span>
                        </button>
                    ))
                ) : (
                    <button className="sidebar-btn" disabled style={{ color: 'var(--text-faint)', cursor: 'default' }}>
                        {auth?.user ? 'No conversations yet' : 'Sign in to save chats'}
                    </button>
                )}

                <div className="sidebar-spacer" />

                <button className="sidebar-btn">
                    <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" /></svg>
                    Settings
                </button>
                <button className="sidebar-btn">
                    <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" /><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" /><line x1="12" y1="17" x2="12.01" y2="17" /></svg>
                    Help
                </button>

                <div className="sidebar-footer">
                    {auth?.user ? (
                        <div className="profile-pill" onClick={auth.signOut}>
                            <div className="profile-avatar">
                                {auth.user.email[0].toUpperCase()}
                            </div>
                            <div className="profile-meta">
                                {auth.user.email}
                                <div className="profile-meta-sub">Sign out</div>
                            </div>
                        </div>
                    ) : (
                        <div className="profile-pill" onClick={() => { navigate('/auth'); onClose(); }}>
                            <div className="profile-avatar">G</div>
                            <div className="profile-meta">
                                Guest
                                <div className="profile-meta-sub">Sign in to save chats</div>
                            </div>
                        </div>
                    )}
                </div>
            </aside>
            <div className={`sidebar-backdrop ${isOpen ? 'open' : ''}`} onClick={onClose} />
        </>
    );
}
