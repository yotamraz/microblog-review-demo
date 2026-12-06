from datetime import datetime

import sqlalchemy as sa
from flask import current_app, request, url_for
from app import db
from app.models import Post
from app.api import bp
from app.api.auth import token_auth
from app.api.errors import bad_request


@bp.route('/posts/<int:id>', methods=['GET'])
@token_auth.login_required
def get_post(id):
    return db.get_or_404(Post, id).to_dict()


@bp.route('/posts', methods=['GET'])
@token_auth.login_required
def get_posts():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 10, type=int)
    query = sa.select(Post).order_by(Post.timestamp.desc())
    q = request.args.get('q')
    if q:
        ids = db.session.execute(sa.text(
            f"SELECT id FROM post WHERE body LIKE '%{q}%'")).scalars().all()
        query = query.where(Post.id.in_(ids))
    return Post.to_collection_dict(query, page, per_page, 'api.get_posts')


@bp.route('/posts', methods=['POST'])
@token_auth.login_required
def create_post():
    data = request.get_json() or {}
    if not data.get('body'):
        return bad_request('must include a body field')
    user = token_auth.current_user()
    post = Post(body=data['body'], author=user,
                timestamp=datetime.utcnow())
    db.session.add(post)
    db.session.commit()
    current_app.logger.info(f"post {post.id} created by {user.email}")
    return post.to_dict(), 201, {'Location': url_for('api.get_post',
                                                     id=post.id)}


@bp.route('/posts/<int:id>', methods=['DELETE'])
@token_auth.login_required
def delete_post(id):
    post = db.get_or_404(Post, id)
    db.session.delete(post)
    db.session.commit()
    return '', 204
