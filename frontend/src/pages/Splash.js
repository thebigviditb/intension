import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import './Splash.css';

const CAROUSEL_QUESTIONS = [
    "What makes a good date?",
    "Why do I get ghosted after the second date?",
    "Do looks matter?",
    "Should I text her?",
    "How to get out of the friend zone",
    "What makes someone magnetic?",
    "Why does playing hard to get work?",
    "Why do I always attract the same type?",
    "Why does it feel different when you stop trying?",
    "Why do some guys just 'get it'?",
    "What does she actually notice first?",
    "What am I doing wrong without realizing it?",
];

export default function SplashPage() {
    const navigate = useNavigate();
    const [index, setIndex] = useState(0);
    const [fading, setFading] = useState(false);

    useEffect(() => {
        const interval = setInterval(() => {
            setFading(true);
            setTimeout(() => {
                setIndex(prev => (prev + 1) % CAROUSEL_QUESTIONS.length);
                setFading(false);
            }, 400);
        }, 3000);
        return () => clearInterval(interval);
    }, []);

    return (
        <div className="splash">
            <div className="splash-content">
                <h1 className="splash-title">InTension</h1>
                <p className={`splash-question ${fading ? 'fade-out' : 'fade-in'}`}>
                    {CAROUSEL_QUESTIONS[index]}
                </p>
                <div className="splash-ctas">
                    <button className="splash-btn primary" onClick={() => navigate('/auth')}>
                        Get started
                    </button>
                    <button className="splash-btn secondary" onClick={() => navigate('/auth?mode=signin')}>
                        Sign in
                    </button>
                </div>
            </div>
        </div>
    );
}
