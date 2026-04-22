import { useState, useEffect, useRef } from 'react';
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

const STATS = [
    {
        number: "1 in 4",
        text: "young men feel lonely every single day",
        source: "Gallup World Poll, 2024",
    },
    {
        number: "53%",
        text: "of single men avoid approaching women out of fear of being seen as creepy",
        source: "YouGov, 2023",
    },
    {
        number: "2%",
        text: "match rate for men on dating apps. Women get 8x more.",
        source: "SwipeStats, 7,000+ profiles",
    },
];

function useOnScreen(ref, threshold = 0.3) {
    const [visible, setVisible] = useState(false);
    useEffect(() => {
        const el = ref.current;
        if (!el) return;
        const observer = new IntersectionObserver(
            ([entry]) => { if (entry.isIntersecting) setVisible(true); },
            { threshold }
        );
        observer.observe(el);
        return () => observer.disconnect();
    }, [ref, threshold]);
    return visible;
}

export default function SplashPage() {
    const navigate = useNavigate();
    const [index, setIndex] = useState(0);
    const [fading, setFading] = useState(false);
    const statRefs = [useRef(null), useRef(null), useRef(null)];
    const statVisible = [
        useOnScreen(statRefs[0]),
        useOnScreen(statRefs[1]),
        useOnScreen(statRefs[2]),
    ];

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
        <div className="splash-page">
            {/* Screen 1: Hero */}
            <section className="splash-hero">
                <div className="splash-content">
                    <h1 className="splash-title">InTension</h1>
                    <div className="splash-subtitle-area">
                        <p className={`splash-question ${fading ? 'fade-out' : 'fade-in'}`}>
                            {CAROUSEL_QUESTIONS[index]}
                        </p>
                    </div>
                </div>
                <div className="splash-scroll-hint">
                    <svg viewBox="0 0 24 24"><path d="M12 5v14M5 12l7 7 7-7" /></svg>
                </div>
            </section>

            {/* Screen 2: Stats */}
            <section className="splash-stats-section">
                <h2 className="splash-stats-headline">
                    Dating is a skill.<br />
                    InTension meets you where you are.
                </h2>
                <div className="splash-stats">
                    {STATS.map((stat, i) => (
                        <div
                            key={i}
                            ref={statRefs[i]}
                            className={`splash-stat ${statVisible[i] ? 'visible' : ''}`}
                            style={{ transitionDelay: `${i * 0.15}s` }}
                        >
                            <div className="splash-stat-number">{stat.number}</div>
                            <div className="splash-stat-text">{stat.text}</div>
                            <div className="splash-stat-source">{stat.source}</div>
                        </div>
                    ))}
                </div>
            </section>

            {/* Screen 3: CTA */}
            <section className="splash-cta-section">
                <h2 className="splash-cta-headline">If any of this sounds like you, we have solutions.</h2>
                <div className="splash-ctas">
                    <button className="splash-btn primary" onClick={() => navigate('/auth')}>
                        Get started
                    </button>
                    <button className="splash-btn secondary" onClick={() => navigate('/auth?mode=signin')}>
                        Sign in
                    </button>
                </div>
            </section>
        </div>
    );
}
