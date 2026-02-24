
import { useSearchParams} from 'react-router-dom'
import type { TradeJournalOperation } from '../types/stocks'
import type { ChangeEvent } from 'react'

export default function TradeJornalOpenCloseRadio() {
const [searchParams, setSearchParams] = useSearchParams();
const currentStatus = searchParams.get('status') || 'all';

    const options: { value: TradeJournalOperation['status']; label: string }[] = [
        { value: 'open', label: 'Открытые акции' },
        { value: 'closed', label: 'Закрытые акции' },
        { value: 'all', label: 'Все акции' },
    ];

    const handleChange = (e: ChangeEvent<HTMLInputElement>) => {
        setSearchParams({status: e.target.value})
    }

    return (
        <>
            {options.map((option) => (
                <label key={option.value} className="mr-2">
                    <input
                        className="mr-1"
                        type="radio"
                        name="trading"
                        value={option.value}
                        checked={currentStatus === option.value}
                        onChange={handleChange}
                    />
                    {option.label}
                </label>
            ))}
        </>
    )
}