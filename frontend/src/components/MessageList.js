import { useEffect, useRef } from 'react';
import './MessageList.css';

export default function MessageList({ messages, busy }) {
    const endRef = useRef(null);

    useEffect(() => {
        endRef.current?.scrollIntoView({ behavior: 'smooth' });
    }, [messages, busy]);

    return (
        <div className="messages">
            {messages.map((msg, i) => (
                <div key={i} className={`msg-row ${msg.role}`}>
                    {msg.role === 'assistant' && (
                        <div className="msg-role">Intension</div>
                    )}
                    <div className={`msg ${msg.role === 'error' ? 'error' : ''}`}>
                        {msg.content}
                    </div>
                </div>
            ))}
            {busy && (
                <div className="msg-row assistant">
                    <div className="msg-role">Intension</div>
                    <div className="msg typing">Thinking...</div>
                </div>
            )}
            <div ref={endRef} />
        </div>
    );
}
