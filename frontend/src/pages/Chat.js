import { useEffect, useRef, useState } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import useAuth from '../hooks/useAuth';
import useChat from '../hooks/useChatContext';
import useActions from '../hooks/useActions';
import ChatInput from '../components/ChatInput';
import MessageList from '../components/MessageList';
import './Chat.css';

const API_BASE = (process.env.REACT_APP_API_URL || "https://5xg0tfvwd2.execute-api.us-west-2.amazonaws.com/prod/api/chat").replace('/api/chat', '');

export default function ChatPage() {
    const auth = useAuth();
    const navigate = useNavigate();
    const location = useLocation();
    const chat = useChat();
    const { createAction } = useActions();
    const scrollRef = useRef(null);
    const inputRef = useRef(null);
    const [onboarded, setOnboarded] = useState(null);
    const fieldReportSent = useRef(false);

    useEffect(() => {
        if (scrollRef.current) {
            scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        }
    }, [chat.messages, chat.busy]);

    // Auto-send field report opener when redirected from action completion
    useEffect(() => {
        const completedAction = location.state?.completedAction;
        if (completedAction && !fieldReportSent.current && !chat.busy) {
            fieldReportSent.current = true;
            chat.reset();
            // Small delay to let reset clear, then send
            setTimeout(() => {
                chat.send(`I just completed my action: "${completedAction}". Here's how it went.`);
            }, 100);
            // Clear the navigation state so refresh doesn't re-trigger
            navigate('/', { replace: true, state: {} });
        }
    }, [location.state, chat, navigate]);

    // Check onboarding status
    useEffect(() => {
        (async () => {
            try {
                const token = await auth?.getIdToken();
                if (!token) return;
                const res = await fetch(`${API_BASE}/api/profile`, {
                    headers: { Authorization: `Bearer ${token}` },
                });
                if (res.ok) {
                    const data = await res.json();
                    setOnboarded(!!data.onboarding?.completed);
                }
            } catch (e) {
                setOnboarded(false);
            }
        })();
    }, [auth]);

    return (
        <div className="chat-app">
            <header className="chat-topbar">
                <div className="chat-topbar-brand">
                    <span className="chat-topbar-dot" />
                    Intension
                </div>
                <div className="chat-topbar-right">
                    <button className="chat-topbar-nav" onClick={() => navigate('/actions')}>
                        Actions
                    </button>
                    <button className="chat-topbar-nav" onClick={() => navigate('/settings')}>
                        Settings
                    </button>
                    <button className="chat-topbar-signout" onClick={() => { chat.reset(); auth.signOut(); }}>
                        Sign out
                    </button>
                </div>
            </header>

            <div className="chat-thread" ref={scrollRef}>
                {onboarded === false && (
                    <div className="onboard-banner">
                        <span>Complete onboarding so InTension has a better idea of who you are</span>
                        <button onClick={() => navigate('/onboard')}>Set up</button>
                    </div>
                )}
                {chat.messages.length === 0 ? (
                    <div className="chat-empty">
                        <h1>What's on your mind?</h1>
                    </div>
                ) : (
                    <MessageList
                        messages={chat.messages}
                        busy={chat.busy}
                        onAcceptAction={createAction}
                        onTweakAction={(actionText) => {
                            inputRef.current?.prefill(`Re: "${actionText}" — What if I `);
                        }}
                    />
                )}
            </div>

            <div className="chat-input-area">
                <div className="chat-input-wrap">
                    <ChatInput
                        ref={inputRef}
                        onSend={chat.send}
                        disabled={chat.busy}
                        placeholder={chat.messages.length === 0 ? "Start typing..." : "Reply..."}
                    />
                </div>
            </div>
        </div>
    );
}
