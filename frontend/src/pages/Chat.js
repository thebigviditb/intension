import useChat from '../hooks/useChat';
import ChatInput from '../components/ChatInput';
import MessageList from '../components/MessageList';
import './Chat.css';

const SUGGESTIONS = [
    { label: "Blown out at the bar", text: "I got blown out at the bar last night and I have no clue what I did wrong" },
    { label: "She stopped texting", text: "We were texting every day and then she just... stopped" },
    { label: "My brain locks up", text: "I see someone I want to talk to and my brain just locks up" },
];

export default function ChatPage({ chatRef }) {
    const chat = useChat();

    // Expose reset to parent (for sidebar "New chat" button)
    if (chatRef) chatRef.current = chat;

    if (chat.messages.length === 0) {
        return (
            <div className="empty-state">
                <h1>So what happened?</h1>
                <p>Tell me about it. The more honest, the better I can help.</p>
                <div className="empty-input-wrap">
                    <ChatInput onSend={chat.send} disabled={chat.busy} placeholder="Start typing..." />
                </div>
                <div className="suggestions">
                    {SUGGESTIONS.map((s, i) => (
                        <button key={i} className="suggestion" onClick={() => chat.send(s.text)}>
                            {s.label}
                        </button>
                    ))}
                </div>
            </div>
        );
    }

    return (
        <>
            <div className="conversation">
                <MessageList messages={chat.messages} busy={chat.busy} />
            </div>
            <div className="input-area">
                <div className="input-wrap">
                    <ChatInput onSend={chat.send} disabled={chat.busy} placeholder="Reply..." />
                    <div className="input-hint">Nothing's saved. Talk freely.</div>
                </div>
            </div>
        </>
    );
}
