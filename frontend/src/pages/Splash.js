import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import './Splash.css';

const CAROUSEL_QUESTIONS = [
    "What makes someone magnetic?",
    "Should I text her?",
    "Why do I always attract the same type?",
    "Do looks matter?",
    "Why does it feel different when you stop trying?",
    "How to get out of the friend zone",
    "What does she actually notice first?",
    "Why do I get ghosted after the second date?",
    "Why do some guys just 'get it'?",
    "What makes a good date?",
    "What am I doing wrong without realizing it?",
    "Why does playing hard to get work?",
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
                <div className="splash-subtitle-area">
                    <p className={`splash-question ${fading ? 'fade-out' : 'fade-in'}`}>
                        {CAROUSEL_QUESTIONS[index]}
                    </p>
                </div>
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
