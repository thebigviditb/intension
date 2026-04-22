import { useState, useCallback } from 'react';
import useAuth from './useAuth';

const API_URL = process.env.REACT_APP_API_URL || "https://ukd45lve3kvj45tahklem6d67q0fbbxm.lambda-url.us-west-2.on.aws/api/chat";

export default function useChat() {
    const auth = useAuth();
    const [messages, setMessages] = useState([]);
    const [busy, setBusy] = useState(false);

    const send = useCallback(async (text) => {
        text = text.trim();
        if (!text || busy) return;

        const userMsg = { role: "user", content: text };
        setMessages(prev => [...prev, userMsg]);
        setBusy(true);

        try {
            const headers = { "Content-Type": "application/json" };
            const token = await auth?.getIdToken();
            if (token) {
                headers["Authorization"] = `Bearer ${token}`;
            }

            const res = await fetch(API_URL, {
                method: "POST",
                headers,
                body: JSON.stringify({ message: text }),
            });

            if (res.status === 429) {
                setMessages(prev => [...prev, { role: "error", content: "Rate limit reached. Try again in a bit." }]);
            } else if (!res.ok) {
                let errText = "Please try again.";
                try {
                    const j = await res.json();
                    if (j.error) errText = j.error;
                } catch (_) {}
                setMessages(prev => [...prev, { role: "error", content: "Something went wrong. " + errText }]);
            } else {
                const data = await res.json();
                const reply = data.reply || "(no reply)";
                const assistantMsg = { role: "assistant", content: reply };
                if (data.proposed_action) {
                    assistantMsg.proposedAction = data.proposed_action;
                }
                setMessages(prev => [...prev, assistantMsg]);
            }
        } catch (err) {
            setMessages(prev => [...prev, { role: "error", content: "Couldn't reach the server. Check your connection." }]);
        } finally {
            setBusy(false);
        }
    }, [busy, auth]);

    const reset = useCallback(() => {
        setMessages([]);
    }, []);

    return { messages, busy, send, reset };
}
