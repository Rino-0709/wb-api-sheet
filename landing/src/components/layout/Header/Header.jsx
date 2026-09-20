import logo from '../../../assets/prime-seller-logo.svg';
import BurgerMenu from './BurgerMenu.jsx';
import './Header.css';
import { publication } from '../../../data/publication';

const links = [
  ['Тарифы', '#pricing'],
  ['Обзор', '#video'],
  ...(publication.testimonialsApproved ? [['Отзывы', '#testimonials']] : []),
  ['Фишки', '#features'],
  ['ИИ', '#ai']
];

export default function Header({ onContactOpen }) {
  return (
    <header className="header">
      <div className="header__inner">
        <a className="header__brand" href="#top" aria-label="Prime Seller">
          <span className="header__logo">
            <img src={logo} alt="" />
          </span>
          <span>Prime Seller</span>
        </a>

        <nav className="header__nav" aria-label="Навигация">
          {links.map(([label, href]) => (
            <a key={href} href={href}>
              {label}
            </a>
          ))}
        </nav>

        <button className="header__action" onClick={() => onContactOpen()} type="button" aria-haspopup="dialog">
          <span>Начать</span>
        </button>

        <BurgerMenu links={links} onContactOpen={onContactOpen} />
      </div>
    </header>
  );
}
