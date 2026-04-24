import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import useAuth from '../hooks/useAuth';
import './Onboard.css';

const API_BASE = (process.env.REACT_APP_API_URL || "https://ukd45lve3kvj45tahklem6d67q0fbbxm.lambda-url.us-west-2.on.aws/api/chat").replace('/api/chat', '');

const DATING_METHODS = [
    { id: "cold_approach", label: "In person / cold approach" },
    { id: "dating_apps", label: "Online / dating apps" },
    { id: "social_circles", label: "Social circles" },
];

const BLOCKERS = [
    { id: "not_the_type", label: "I don't feel like I'm the kind of guy girls go for" },
    { id: "nothing_lands", label: "I put myself out there but nothing ever seems to land" },
    { id: "things_fizzle", label: "Things start well but fizzle out" },
    { id: "grow_relationship", label: "I have a girlfriend and I'm trying to grow our relationship" },
    { id: "generating_attraction", label: "I have trouble generating attraction" },
    { id: "other", label: "Other" },
];

const GOALS = [
    { id: "monogamous", label: "Finding a great monogamous relationship" },
    { id: "casual", label: "Build a roster / casual dating" },
    { id: "social_dynamics", label: "Just understand social dynamics" },
    { id: "other", label: "Other" },
];

export default function OnboardPage() {
    const auth = useAuth();
    const navigate = useNavigate();
    const [step, setStep] = useState(0);
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState('');

    // Answers
    const [datingMethods, setDatingMethods] = useState([]);
    const [blocker, setBlocker] = useState('');
    const [blockerOther, setBlockerOther] = useState('');
    const [goal, setGoal] = useState('');
    const [goalOther, setGoalOther] = useState('');

    // Check if already onboarded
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
                    if (data.onboarding?.completed) {
                        navigate('/', { replace: true });
                    }
                }
            } catch (e) {}
        })();
    }, [auth, navigate]);

    const toggleMethod = (id) => {
        setDatingMethods(prev =>
            prev.includes(id) ? prev.filter(m => m !== id) : [...prev, id]
        );
    };

    const canAdvance = () => {
        if (step === 0) return datingMethods.length > 0;
        if (step === 1) return blocker && (blocker !== 'other' || blockerOther.trim());
        if (step === 2) return goal && (goal !== 'other' || goalOther.trim());
        return false;
    };

    const handleNext = async () => {
        setError('');
        if (step < 2) {
            setStep(step + 1);
            return;
        }

        // Submit
        setSubmitting(true);
        try {
            const token = await auth.getIdToken();
            const res = await fetch(`${API_BASE}/api/onboard`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Authorization: `Bearer ${token}`,
                },
                body: JSON.stringify({
                    dating_methods: datingMethods,
                    blocker,
                    blocker_other: blockerOther,
                    goal,
                    goal_other: goalOther,
                }),
            });
            if (res.ok || res.status === 409) {
                navigate('/', { replace: true });
            } else {
                const data = await res.json();
                setError(data.error || 'Something went wrong.');
            }
        } catch (e) {
            setError('Could not reach server.');
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <div className="onboard">
            <div className="onboard-card">
                {step === 0 && (
                    <div className="onboard-step">
                        <h2>How do you usually date?</h2>
                        <p className="onboard-hint">Select all that apply</p>
                        <div className="onboard-options">
                            {DATING_METHODS.map(m => (
                                <button
                                    key={m.id}
                                    className={`onboard-option multi ${datingMethods.includes(m.id) ? 'selected' : ''}`}
                                    onClick={() => toggleMethod(m.id)}
                                >
                                    {m.label}
                                </button>
                            ))}
                        </div>
                    </div>
                )}

                {step === 1 && (
                    <div className="onboard-step">
                        <h2>What's the biggest thing holding you back?</h2>
                        <div className="onboard-options">
                            {BLOCKERS.map(b => (
                                <button
                                    key={b.id}
                                    className={`onboard-option ${blocker === b.id ? 'selected' : ''}`}
                                    onClick={() => setBlocker(b.id)}
                                >
                                    {b.label}
                                </button>
                            ))}
                        </div>
                        {blocker === 'other' && (
                            <input
                                className="onboard-input"
                                placeholder="What's holding you back?"
                                value={blockerOther}
                                onChange={e => setBlockerOther(e.target.value)}
                                autoFocus
                            />
                        )}
                    </div>
                )}

                {step === 2 && (
                    <div className="onboard-step">
                        <h2>What does success look like to you?</h2>
                        <div className="onboard-options">
                            {GOALS.map(g => (
                                <button
                                    key={g.id}
                                    className={`onboard-option ${goal === g.id ? 'selected' : ''}`}
                                    onClick={() => setGoal(g.id)}
                                >
                                    {g.label}
                                </button>
                            ))}
                        </div>
                        {goal === 'other' && (
                            <input
                                className="onboard-input"
                                placeholder="What does success look like?"
                                value={goalOther}
                                onChange={e => setGoalOther(e.target.value)}
                                autoFocus
                            />
                        )}
                    </div>
                )}

                {error && <div className="onboard-error">{error}</div>}

                <div className="onboard-actions">
                    {step > 0 && (
                        <button className="onboard-btn back" onClick={() => setStep(step - 1)}>
                            Back
                        </button>
                    )}
                    <button
                        className="onboard-btn next"
                        onClick={handleNext}
                        disabled={!canAdvance() || submitting}
                    >
                        {step === 2 ? (submitting ? 'Finishing...' : 'Finish') : 'Next'}
                    </button>
                </div>

                <button className="onboard-skip" onClick={() => navigate('/')}>
                    Skip for now
                </button>
            </div>
        </div>
    );
}
