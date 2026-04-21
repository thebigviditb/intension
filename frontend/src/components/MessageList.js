import { useEffect, useRef, useState } from 'react';
import './MessageList.css';

export default function MessageList({ messages, busy, onAcceptAction }) {
    const endRef = useRef(null);

    useEffect(() => {
        endRef.current?.scrollIntoView({ behavior: 'smooth' });
    }, [messages, busy]);

    return (
        <div className="messages">
            {messages.map((msg, i) => (
                <div key={i}>
                    <div className={`msg-row ${msg.role}`}>
                        {msg.role === 'assistant' && (
                            <div className="msg-role">Intension</div>
                        )}
                        {msg.images && msg.images.length > 0 && (
                            <div className="msg-images">
                                {msg.images.map((img, j) => (
                                    <img key={j} src={img.preview} alt="" className="msg-image" />
                                ))}
                            </div>
                        )}
                        {msg.content && (
                            <div className={`msg ${msg.role === 'error' ? 'error' : ''}`}>
                                {msg.content}
                            </div>
                        )}
                    </div>
                    {msg.sources && msg.sources.length > 0 && (
                        <SourceButton sources={msg.sources} />
                    )}
                    {msg.proposedAction && (
                        <ActionCard
                            text={msg.proposedAction}
                            estimatedMinutes={msg.estimatedMinutes}
                            onAccept={onAcceptAction}
                        />
                    )}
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

function ActionCard({ text, estimatedMinutes, onAccept }) {
    const [accepted, setAccepted] = useState(false);

    const handleAccept = async () => {
        if (accepted) return;
        const success = await onAccept?.(text, estimatedMinutes);
        if (success) setAccepted(true);
    };

    return (
        <div className="action-card">
            <div className="action-card-label">Suggested action</div>
            <div className="action-card-text">{text}</div>
            {estimatedMinutes && (
                <div className="action-card-time">
                    {estimatedMinutes < 60
                        ? `~${estimatedMinutes} min`
                        : `~${Math.floor(estimatedMinutes / 60)}h${estimatedMinutes % 60 ? ` ${estimatedMinutes % 60}m` : ''}`
                    }
                </div>
            )}
            {accepted ? (
                <div className="action-card-accepted">Added to your actions</div>
            ) : (
                <button className="action-card-btn" onClick={handleAccept}>
                    Accept challenge
                </button>
            )}
        </div>
    );
}

function SourceButton({ sources }) {
    const [expanded, setExpanded] = useState(false);

    return (
        <div className="source-wrap">
            <button className="source-btn" onClick={() => setExpanded(!expanded)}>
                <svg viewBox="0 0 24 24" width="12" height="12" className={expanded ? 'rotated' : ''}><path d="M9 18l6-6-6-6" /></svg>
                {sources.length === 1 ? '1 source' : `${sources.length} sources`}
            </button>
            {expanded && (
                <div className="source-list">
                    {sources.map((s, i) => (
                        <div key={i} className="source-item">{s}</div>
                    ))}
                </div>
            )}
        </div>
    );
}
