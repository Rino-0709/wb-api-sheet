import { Play, ScanSearch } from 'lucide-react';
import './VideoReview.css';
import { contacts } from '../../../data/contacts';

export default function VideoReview() {
  return (
    <section className="video-review" id="video">
      <div className="section-shell video-review__grid">
        <div>
          <span className="eyebrow">Обзор сервиса</span>
          <h2 className="section-title">Покажите командe цифры так, чтобы их сразу поняли</h2>
          <p className="section-lead">
            Видеообзор готовится. Пока узнать о подключении и доступных отчётах можно в Telegram-боте.
          </p>
        </div>
        <div className="video-review__player" aria-label="Перейти к подключению сервиса">
          <a className="video-review__play" href={contacts.telegram} target="_blank" rel="noopener noreferrer" aria-label="Открыть бот подключения">
            <Play size={34} fill="currentColor" />
          </a>
          <div className="video-review__screen">
            <div className="video-review__scan"><ScanSearch size={22} /> Демонстрация интерфейса</div>
            <div className="video-review__line video-review__line--wide" />
            <div className="video-review__line" />
            <div className="video-review__cards">
              <span />
              <span />
              <span />
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
