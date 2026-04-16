import { useNavigate } from 'react-router-dom';
import './Splash.css';

export default function SplashPage() {
    const navigate = useNavigate();

    return (
        <div className="splash">
            <div className="splash-content">
                <div className="splash-brand">
                    <span className="splash-dot" />
                    Intension
                </div>
                <h1>So what happened?</h1>
                <p>Tell me about it. The more honest, the better I can help.</p>
                <div className="splash-ctas">
                    <button className="splash-btn primary" onClick={() => navigate('/auth')}>
                        Get started
                    </button>
                    <button className="splash-btn secondary" onClick={() => navigate('/auth?mode=signin')}>
                        Sign in
                    </button>
                </div>
                <div className="splash-features">
                    <div className="splash-feature">
                        <div className="splash-feature-num">1</div>
                        <div>
                            <strong>Describe your situation</strong>
                            <span>What happened, how it felt. No judgment.</span>
                        </div>
                    </div>
                    <div className="splash-feature">
                        <div className="splash-feature-num">2</div>
                        <div>
                            <strong>Get a real diagnosis</strong>
                            <span>Not generic advice. What actually went wrong and why.</span>
                        </div>
                    </div>
                    <div className="splash-feature">
                        <div className="splash-feature-num">3</div>
                        <div>
                            <strong>Build over time</strong>
                            <span>Your coach remembers every conversation. Progress compounds.</span>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    );
}
