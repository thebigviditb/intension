import { useState, useCallback, useRef } from 'react';
import useAuth from './useAuth';

const API_URL = process.env.REACT_APP_API_URL || "https://5xg0tfvwd2.execute-api.us-west-2.amazonaws.com/prod/api/chat";

export default function useChat() {
    const auth = useAuth();
    const [messages, setMessages] = useState([]);
    const [busy, setBusy] = useState(false);
    const conversationIdRef = useRef(null);

    const send = useCallback(async (text) => {
        text = text.trim();
        if (!text || busy) return;

        const userMsg = { role: "user", content: text };
        const history = [...messages, userMsg];
        setMessages(history);
        setBusy(true);

        try {
            const headers = { "Content-Type": "application/json" };

            // Attach auth token if signed in
            if (auth?.getIdToken) {
                const token = await auth.getIdToken();
                if (token) {
                    headers["Authorization"] = `Bearer ${token}`;
                }
            }

            const res = await fetch(API_URL, {
                method: "POST",
                headers,
                body: JSON.stringify({
                    message: text,
                    history: messages,
                    conversation_id: conversationIdRef.current,
                }),
            });

            if (res.status === 429) {
                setMessages([...history, { role: "error", content: "Rate limit reached. Try again in a bit." }]);
            } else if (!res.ok) {
                let errText = "Please try again.";
                try {
                    const j = await res.json();
                    if (j.error) errText = j.error;
                } catch (_) {}
                setMessages([...history, { role: "error", content: "Something went wrong. " + errText }]);
            } else {
                const data = await res.json();
                const reply = data.reply || "(no reply)";
                if (data.conversation_id) {
                    conversationIdRef.current = data.conversation_id;
                }
                setMessages([...history, { role: "assistant", content: reply }]);
            }
        } catch (err) {
            setMessages([...history, { role: "error", content: "Couldn't reach the server. Check your connection." }]);
        } finally {
            setBusy(false);
        }
    }, [messages, busy, auth]);

    const reset = useCallback(() => {
        setMessages([]);
        conversationIdRef.current = null;
    }, []);

    const loadConversation = useCallback((msgs, convId) => {
        setMessages(msgs);
        conversationIdRef.current = convId;
    }, []);

    return { messages, busy, send, reset, loadConversation, conversationId: conversationIdRef.current };
}
