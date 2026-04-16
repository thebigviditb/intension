import { useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import useAuth from '../hooks/useAuth';
import useChat from '../hooks/useChatContext';
import useActions from '../hooks/useActions';
import ChatInput from '../components/ChatInput';
import MessageList from '../components/MessageList';
import './Chat.css';

export default function ChatPage() {
    const auth = useAuth();
    const navigate = useNavigate();
    const chat = useChat();
    const { createAction } = useActions();
    const scrollRef = useRef(null);

    useEffect(() => {
        if (scrollRef.current) {
            scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
        }
    }, [chat.messages, chat.busy]);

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
                {chat.messages.length === 0 ? (
                    <div className="chat-empty">
                        <h1>What's on your mind?</h1>
                        <p>Tell me about a recent interaction, something you're stuck on, or pick up where we left off.</p>
                    </div>
                ) : (
                    <MessageList
                        messages={chat.messages}
                        busy={chat.busy}
                        onAcceptAction={createAction}
                    />
                )}
            </div>

            <div className="chat-input-area">
                <div className="chat-input-wrap">
                    <ChatInput
                        onSend={chat.send}
                        disabled={chat.busy}
                        placeholder={chat.messages.length === 0 ? "Start typing..." : "Reply..."}
                    />
                </div>
            </div>
        </div>
    );
}
