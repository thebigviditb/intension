import './SuggestionsBar.css';

export default function SuggestionsBar({ suggestions, onPick, disabled = false }) {
    if (!suggestions || suggestions.length === 0) return null;
    return (
        <div className="suggestions-bar" role="list">
            {suggestions.slice(0, 3).map((s, i) => (
                <button
                    key={i}
                    type="button"
                    role="listitem"
                    className="suggestion-chip"
                    disabled={disabled}
                    onClick={() => onPick(s)}
                    aria-label={`Use suggestion: ${s}`}
                >
                    {s}
                </button>
            ))}
        </div>
    );
}
