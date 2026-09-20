import { Mail, Send } from 'lucide-react';
import logo from '../../../assets/prime-seller-logo.svg';
import { contacts } from '../../../data/contacts';
import { publication } from '../../../data/publication';
import './Footer.css';

export default function Footer({ footerRef }) {
  return (
    <footer className="footer" id="footer" ref={footerRef}>
      <div className="section-shell footer__grid">
        <div>
          <a className="footer__brand" href="#top">
            <span><img src={logo} alt="" /></span>
            Prime Seller
          </a>
          <p>Оцифровка Wildberries и отчеты для селлеров. ИИ-помощник и расширенная аналитика — в разработке.</p>
        </div>

        <div className="footer__contacts">
          {publication.emailApproved && <a href={`mailto:${contacts.email}`}><Mail size={18} /> {contacts.email}</a>}
          <a href={contacts.telegram} target="_blank" rel="noreferrer"><Send size={18} /> Бот подключения</a>
        </div>
      </div>
    </footer>
  );
}
