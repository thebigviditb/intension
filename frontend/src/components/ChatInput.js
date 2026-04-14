import { useState, useRef, useCallback } from 'react';
import './ChatInput.css';

export default function ChatInput({ onSend, disabled, placeholder = "Start typing..." }) {
    const [value, setValue] = useState('');
    const textareaRef = useRef(null);

    const autosize = useCallback(() => {
        const el = textareaRef.current;
        if (!el) return;
        el.style.height = 'auto';
        el.style.height = Math.min(el.scrollHeight, 200) + 'px';
    }, []);

    const handleSubmit = (e) => {
        e.preventDefault();
        if (!value.trim() || disabled) return;
        onSend(value);
        setValue('');
        if (textareaRef.current) {
            textareaRef.current.style.height = 'auto';
        }
    };

    const handleKeyDown = (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSubmit(e);
        }
    };

    return (
        <form className="input-box" onSubmit={handleSubmit}>
            <textarea
                ref={textareaRef}
                className="chat-input"
                placeholder={placeholder}
                rows={1}
                value={value}
                onChange={(e) => { setValue(e.target.value); autosize(); }}
                onKeyDown={handleKeyDown}
                autoComplete="off"
            />
            <button type="submit" className="send-btn" disabled={disabled || !value.trim()}>
                <svg viewBox="0 0 24 24"><path d="M5 12h14M13 5l7 7-7 7" /></svg>
            </button>
        </form>
    );
}
